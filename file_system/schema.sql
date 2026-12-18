PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS events (
 tenant TEXT NOT NULL, seq INTEGER NOT NULL, at_ns INTEGER NOT NULL,
 actor TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL,
 prev_hash TEXT NOT NULL, digest TEXT NOT NULL,
 PRIMARY KEY(tenant,seq)
);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT,'append only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT,'append only'); END;
CREATE TABLE IF NOT EXISTS memory (
 tenant TEXT NOT NULL, path TEXT NOT NULL, version INTEGER NOT NULL,
 body TEXT NOT NULL, source TEXT NOT NULL, state TEXT NOT NULL,
 author TEXT NOT NULL, digest TEXT NOT NULL, expires_ns INTEGER,
 PRIMARY KEY(tenant,path,version)
);
CREATE TABLE IF NOT EXISTS trust (
 tenant TEXT NOT NULL, subject TEXT NOT NULL, score REAL NOT NULL, level INTEGER NOT NULL,
 updated_ns INTEGER NOT NULL, PRIMARY KEY(tenant,subject)
);
CREATE TABLE IF NOT EXISTS budgets (
 tenant TEXT NOT NULL, subject TEXT NOT NULL, remaining INTEGER NOT NULL CHECK(remaining>=0),
 PRIMARY KEY(tenant,subject)
);
CREATE TABLE IF NOT EXISTS calls (
 tenant TEXT NOT NULL, call_id TEXT NOT NULL, subject TEXT NOT NULL, service TEXT NOT NULL,
 request_hash TEXT NOT NULL, units INTEGER NOT NULL, state TEXT NOT NULL,
 result TEXT, PRIMARY KEY(tenant,call_id)
);
CREATE TABLE IF NOT EXISTS tasks (
 tenant TEXT NOT NULL, task_id TEXT NOT NULL, crew TEXT NOT NULL, payload TEXT NOT NULL,
 dependencies TEXT NOT NULL, state TEXT NOT NULL, owner TEXT, fence INTEGER NOT NULL DEFAULT 0,
 lease_ns INTEGER, result TEXT, attempts INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(tenant,task_id)
);
CREATE TABLE IF NOT EXISTS approvals (
 tenant TEXT NOT NULL, approval_id TEXT NOT NULL, subject TEXT NOT NULL,
 service TEXT NOT NULL, request_hash TEXT NOT NULL, expires_ns INTEGER NOT NULL,
 requested_by TEXT NOT NULL, approved_by TEXT, state TEXT NOT NULL,
 PRIMARY KEY(tenant,approval_id)
);
CREATE INDEX IF NOT EXISTS memory_latest ON memory(tenant,path,version DESC);
CREATE INDEX IF NOT EXISTS tasks_claim ON tasks(tenant,crew,state,lease_ns);
CREATE INDEX IF NOT EXISTS events_kind ON events(tenant,kind,seq);
CREATE TABLE IF NOT EXISTS object_blobs (
 tenant TEXT NOT NULL, key_id TEXT NOT NULL, object_id TEXT NOT NULL,
 size_bytes INTEGER NOT NULL CHECK(size_bytes >= 0),
 nonce TEXT NOT NULL, ciphertext TEXT NOT NULL,
 PRIMARY KEY(tenant,key_id,object_id)
);
CREATE TABLE IF NOT EXISTS object_refs (
 tenant TEXT NOT NULL, path TEXT NOT NULL, version INTEGER NOT NULL,
 key_id TEXT NOT NULL, object_id TEXT NOT NULL,
 state TEXT NOT NULL, author TEXT NOT NULL, media_type TEXT NOT NULL,
 source TEXT NOT NULL, expires_ns INTEGER,
 PRIMARY KEY(tenant,path,version),
 FOREIGN KEY(tenant,key_id,object_id) REFERENCES object_blobs(tenant,key_id,object_id)
);
CREATE INDEX IF NOT EXISTS object_refs_latest ON object_refs(tenant,path,version DESC);
CREATE TABLE IF NOT EXISTS plan_runs (
 tenant TEXT NOT NULL, plan_id TEXT NOT NULL, creator TEXT NOT NULL,
 spec TEXT NOT NULL, spec_hash TEXT NOT NULL, state TEXT NOT NULL,
 reviewer TEXT, PRIMARY KEY(tenant,plan_id)
);
CREATE TABLE IF NOT EXISTS model_runs (
 tenant TEXT NOT NULL, run_id TEXT NOT NULL, subject TEXT NOT NULL,
 provider TEXT NOT NULL, request_hash TEXT NOT NULL, evidence TEXT NOT NULL,
 state TEXT NOT NULL, result TEXT, PRIMARY KEY(tenant,run_id)
);
CREATE TABLE IF NOT EXISTS agent_manifests(
 tenant TEXT NOT NULL, subject TEXT NOT NULL, version INTEGER NOT NULL,
 manifest TEXT NOT NULL, manifest_hash TEXT NOT NULL, state TEXT NOT NULL,
 author TEXT NOT NULL, reviewer TEXT,
 PRIMARY KEY(tenant,subject,version)
);
CREATE TABLE IF NOT EXISTS tenant_enforcement(
 tenant TEXT PRIMARY KEY, enabled_ns INTEGER NOT NULL, actor TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_holds(
 tenant TEXT NOT NULL, subject TEXT NOT NULL, state TEXT NOT NULL,
 actor TEXT NOT NULL, reason TEXT NOT NULL, updated_ns INTEGER NOT NULL,
 PRIMARY KEY(tenant,subject)
);
CREATE TABLE IF NOT EXISTS task_reviews(
 tenant TEXT NOT NULL, task_id TEXT NOT NULL, fence INTEGER NOT NULL,
 subject TEXT NOT NULL, crew TEXT NOT NULL, reviewer TEXT NOT NULL,
 observed_ns INTEGER NOT NULL, metrics TEXT NOT NULL, critical INTEGER NOT NULL,
 evidence TEXT NOT NULL, PRIMARY KEY(tenant,task_id,fence)
);
CREATE TABLE IF NOT EXISTS memory_proposals(
 tenant TEXT NOT NULL, proposal_id TEXT NOT NULL, author TEXT NOT NULL,
 spec TEXT NOT NULL, spec_hash TEXT NOT NULL, state TEXT NOT NULL, reviewer TEXT,
 PRIMARY KEY(tenant,proposal_id)
);
CREATE TABLE IF NOT EXISTS federation_bundles(
 tenant TEXT NOT NULL, bundle_id TEXT NOT NULL, direction TEXT NOT NULL,
 peer TEXT NOT NULL, bundle_digest TEXT NOT NULL, created_ns INTEGER NOT NULL,
 PRIMARY KEY(tenant,bundle_id,direction)
);
CREATE TABLE IF NOT EXISTS capability_grants(
 tenant TEXT NOT NULL, grant_id TEXT NOT NULL, subject TEXT NOT NULL,
 claims TEXT NOT NULL, token_hash TEXT NOT NULL, state TEXT NOT NULL,
 PRIMARY KEY(tenant,grant_id)
);
CREATE TABLE IF NOT EXISTS improvement_runs(
 tenant TEXT NOT NULL, experiment_id TEXT NOT NULL, author TEXT NOT NULL,
 spec TEXT NOT NULL, spec_hash TEXT NOT NULL, state TEXT NOT NULL, reviewer TEXT,
 report TEXT, report_hash TEXT, PRIMARY KEY(tenant,experiment_id)
);
CREATE TABLE IF NOT EXISTS repair_runs(
 tenant TEXT NOT NULL, repair_id TEXT NOT NULL, author TEXT NOT NULL,
 spec TEXT NOT NULL, spec_hash TEXT NOT NULL, state TEXT NOT NULL, reviewer TEXT,
 PRIMARY KEY(tenant,repair_id)
);
CREATE TABLE IF NOT EXISTS rsi_rollouts(
 tenant TEXT NOT NULL, rollout_id TEXT NOT NULL, crew TEXT NOT NULL, generation INTEGER NOT NULL,
 experiment_id TEXT NOT NULL, spec TEXT NOT NULL, spec_hash TEXT NOT NULL, state TEXT NOT NULL,
 author TEXT NOT NULL, expires_ns INTEGER NOT NULL, reviewer TEXT, reason TEXT,
 PRIMARY KEY(tenant,rollout_id), UNIQUE(tenant,experiment_id), UNIQUE(tenant,crew,generation)
);
CREATE UNIQUE INDEX IF NOT EXISTS rsi_one_live_crew ON rsi_rollouts(tenant,crew) WHERE state IN ('canary','promoted');
CREATE TABLE IF NOT EXISTS rsi_observations(
 tenant TEXT NOT NULL, rollout_id TEXT NOT NULL, task_id TEXT NOT NULL, fence INTEGER NOT NULL,
 stage TEXT NOT NULL, claimed_ns INTEGER NOT NULL,
 PRIMARY KEY(tenant,rollout_id,task_id,fence),
 FOREIGN KEY(tenant,rollout_id) REFERENCES rsi_rollouts(tenant,rollout_id)
);
CREATE INDEX IF NOT EXISTS rsi_task_samples ON rsi_observations(tenant,task_id,fence);
CREATE TABLE IF NOT EXISTS healing_incidents(
 tenant TEXT NOT NULL, incident_id TEXT NOT NULL, kind TEXT NOT NULL, resource TEXT NOT NULL,
 fence INTEGER NOT NULL, reason TEXT NOT NULL, state TEXT NOT NULL, evidence TEXT NOT NULL,
 evidence_hash TEXT NOT NULL, opened_ns INTEGER NOT NULL, reviewer TEXT, resolution TEXT,
 PRIMARY KEY(tenant,incident_id)
);
CREATE INDEX IF NOT EXISTS healing_resource ON healing_incidents(tenant,kind,resource,reason);
CREATE TABLE IF NOT EXISTS adapter_circuits(
 tenant TEXT NOT NULL, kind TEXT NOT NULL, adapter TEXT NOT NULL, state TEXT NOT NULL,
 failures INTEGER NOT NULL, retry_ns INTEGER NOT NULL, updated_ns INTEGER NOT NULL, probe_id TEXT,
 PRIMARY KEY(tenant,kind,adapter)
);
CREATE TABLE IF NOT EXISTS learning_bundles(
 tenant TEXT NOT NULL, bundle_id TEXT NOT NULL, direction TEXT NOT NULL, peer TEXT NOT NULL,
 content TEXT NOT NULL, bundle_hash TEXT NOT NULL, state TEXT NOT NULL, author TEXT NOT NULL, reviewer TEXT,
 PRIMARY KEY(tenant,bundle_id,direction)
);
CREATE TABLE IF NOT EXISTS effect_outbox(
 tenant TEXT NOT NULL,effect_id TEXT NOT NULL,subject TEXT NOT NULL,crew TEXT NOT NULL,
 task_id TEXT NOT NULL,task_fence INTEGER NOT NULL,sink TEXT NOT NULL,key_id TEXT NOT NULL,
 spec TEXT NOT NULL,request_hash TEXT NOT NULL,manifest_hash TEXT NOT NULL,state TEXT NOT NULL,
 dispatch_fence INTEGER NOT NULL,dispatcher TEXT,dispatch_until_ns INTEGER,receipt TEXT,reason TEXT,
 deadline_ns INTEGER NOT NULL,PRIMARY KEY(tenant,effect_id)
);
CREATE INDEX IF NOT EXISTS effect_task ON effect_outbox(tenant,task_id,task_fence,state);

CREATE TABLE IF NOT EXISTS qualification_runs(
 tenant TEXT NOT NULL,qualification_id TEXT NOT NULL,experiment_id TEXT NOT NULL,
 author TEXT NOT NULL,spec TEXT NOT NULL,spec_hash TEXT NOT NULL,state TEXT NOT NULL,
 reviewer TEXT,report TEXT,report_hash TEXT,created_ns INTEGER NOT NULL,
 PRIMARY KEY(tenant,qualification_id),UNIQUE(tenant,experiment_id)
);
CREATE TABLE IF NOT EXISTS forecast_batches(
 tenant TEXT NOT NULL,batch_id TEXT NOT NULL,crew TEXT NOT NULL,author TEXT NOT NULL,
 spec TEXT NOT NULL,spec_hash TEXT NOT NULL,state TEXT NOT NULL,reviewer TEXT,report TEXT,
 report_hash TEXT,settled_seq INTEGER,due_ns INTEGER NOT NULL,PRIMARY KEY(tenant,batch_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS forecast_one_pending ON forecast_batches(tenant,crew) WHERE state='pending';
CREATE TABLE IF NOT EXISTS forecast_members(
 tenant TEXT NOT NULL,batch_id TEXT NOT NULL,task_id TEXT NOT NULL,fence INTEGER NOT NULL,
 PRIMARY KEY(tenant,task_id,fence),FOREIGN KEY(tenant,batch_id) REFERENCES forecast_batches(tenant,batch_id)
);
CREATE TABLE IF NOT EXISTS shadow_studies(
 tenant TEXT NOT NULL,study_id TEXT NOT NULL,crew TEXT NOT NULL,author TEXT NOT NULL,
 spec TEXT NOT NULL,spec_hash TEXT NOT NULL,state TEXT NOT NULL,approver TEXT,evaluator TEXT,
 report TEXT,report_hash TEXT,expires_ns INTEGER NOT NULL,PRIMARY KEY(tenant,study_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS shadow_one_open ON shadow_studies(tenant,crew) WHERE state IN ('registered','active');
CREATE TABLE IF NOT EXISTS shadow_members(
 tenant TEXT NOT NULL,study_id TEXT NOT NULL,batch_id TEXT NOT NULL,ordinal INTEGER NOT NULL,
 PRIMARY KEY(tenant,batch_id),UNIQUE(tenant,study_id,ordinal),
 FOREIGN KEY(tenant,study_id) REFERENCES shadow_studies(tenant,study_id),
 FOREIGN KEY(tenant,batch_id) REFERENCES forecast_batches(tenant,batch_id) DEFERRABLE INITIALLY DEFERRED
);
CREATE TABLE IF NOT EXISTS recovery_drills(
 tenant TEXT NOT NULL,drill_id TEXT NOT NULL,author TEXT NOT NULL,spec TEXT NOT NULL,spec_hash TEXT NOT NULL,
 state TEXT NOT NULL,reviewer TEXT,report TEXT,report_hash TEXT,PRIMARY KEY(tenant,drill_id)
);
CREATE TABLE IF NOT EXISTS research_portfolios(
 tenant TEXT NOT NULL,portfolio_id TEXT NOT NULL,author TEXT NOT NULL,spec TEXT NOT NULL,spec_hash TEXT NOT NULL,
 state TEXT NOT NULL,reviewer TEXT,reason TEXT,PRIMARY KEY(tenant,portfolio_id)
);
CREATE TABLE IF NOT EXISTS recovery_genomes(
 tenant TEXT NOT NULL,genome_id TEXT NOT NULL,author TEXT NOT NULL,spec TEXT NOT NULL,spec_hash TEXT NOT NULL,
 state TEXT NOT NULL,reviewer TEXT,reason TEXT,PRIMARY KEY(tenant,genome_id)
);
CREATE TABLE IF NOT EXISTS lineage_reviews(
 tenant TEXT NOT NULL,review_id TEXT NOT NULL,rollout_id TEXT NOT NULL,author TEXT NOT NULL,spec TEXT NOT NULL,
 spec_hash TEXT NOT NULL,state TEXT NOT NULL,reviewer TEXT,report TEXT,report_hash TEXT,
 PRIMARY KEY(tenant,review_id),UNIQUE(tenant,rollout_id)
);
CREATE TABLE IF NOT EXISTS fitness_studies(
 tenant TEXT NOT NULL, study_id TEXT NOT NULL, crew TEXT NOT NULL, author TEXT NOT NULL,
 spec TEXT NOT NULL, spec_hash TEXT NOT NULL, state TEXT NOT NULL, reviewer TEXT,
 report TEXT, report_hash TEXT, PRIMARY KEY(tenant,study_id)
);
CREATE TABLE IF NOT EXISTS maintenance_portfolios(
 tenant TEXT NOT NULL, portfolio_id TEXT NOT NULL, author TEXT NOT NULL,
 spec TEXT NOT NULL, spec_hash TEXT NOT NULL, state TEXT NOT NULL,
 reviewer TEXT, reason TEXT, PRIMARY KEY(tenant,portfolio_id)
);
