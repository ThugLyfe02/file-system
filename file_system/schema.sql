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
