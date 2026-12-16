# Phase 2 design, invariants, and verification

## Transaction journal and recovery

All application mutations to the six managed tables emit a SQL-triggered before/after record. Before the transaction commits, the kernel verifies the pending records have a matching authenticated application actor and tenant, then appends a hash-bound projection.commit event and stores the corresponding private journal batch. Transaction abort rolls back both data and evidence. The journal is not returned by the HTTP API; audit events contain digests and counts only.

Replay applies changes in event sequence and ordinal order. Every before-image must equal the reconstructed prior row; every subsequent key must be unique. Verification also compares reconstructed and live rows and detects missing, unbound or modified journal batches. A snapshot is a metadata-only state digest at a sealed transaction boundary. Event-only observations do not form new projection boundaries. Replay does not issue tools or reproduce external side effects.

**Upgrade constraint:** a database created before projection journaling is not silently accepted as a verified historical baseline. Existing data will fail projection verification. For development, recreate disposable data. Production migration requires a separately reviewed baseline attestation, backup and replay strategy; no historical state is fabricated. The fresh-database demo and tests run the full journal from first mutation.

The offline backup routine uses SQLite's backup API, verifies all tenant ledgers and projections in the copy, then publishes a new file atomically without overwriting existing destinations. The destination contains all records, including private memory and the journal. File permissions are restrictive but encryption, external backup transport and key rotation remain deployment responsibilities.

Ed25519 witness signing uses an independently held private key, domain-separated canonical JSON and the pinned public key fingerprint. The prefix signature can be retained outside the database and checked against later history. OpenSSL 3 is required for signing. No real signing key is bundled, no private key is loaded by the API. Independent witnessing and secure key custody must be configured operationally.

## Risk-specific action controls

A service can require an independent approval and a live task lease. An approval is tenant/subject/service/request-digest bound, expires, is explicitly reviewed against matching request content, and may be consumed once. Its consumption, lease validation, budget reservation and call registration happen in one transaction. A failed reservation rolls back consumption. Completed idempotent responses can be returned to the same authorized caller without re-dispatching. The approval mechanism does not automatically authorize arbitrary external services.

Lease renewal cannot resurrect expired work. Cancellation advances its fencing number and prevents old workers from completing the task. Failed, canceled or blocked dependencies block downstream jobs on polling. In-progress external side effects cannot be revoked by local lease expiration; such adapters need independently enforced remote fencing and reconciliation. The supplied adapters are fixed pure functions in bounded subprocesses. They inherit no application secrets through their execution environment, do not accept paths or code, and have bounded input/output/time and POSIX resource ceilings. This is not a network namespace or hostile-code sandbox.

## Intelligence

The hybrid ranker first scopes material to current, approved, non-expired memory under the caller's permissions. It uses BM25 and signed hashed Unicode character trigram features, with deterministic reciprocal-rank fusion. Feature vectors are an intentionally local lexical approximation, not neural embeddings or a semantic quality claim. Weak vector collisions are excluded with a heuristic threshold. Retrieval is bounded to 2,000 visible candidates; larger collections fail closed rather than silently sample. Excerpts include exact character offsets.

Graph exploration reads structured facts only: typed entity references can be followed, ordinary strings cannot. Multiple incompatible values for one subject/predicate are marked as conflicts; those edges are not traversed. Breadth/depth bounds and visited-set handling prevent runaway cycles. The graph uses current valid time; the temporal fact resolver still supports historical known-at and valid-at queries.

Offline evaluation accepts explicit labeled cases. It measures recall, reciprocal rank, precision, forbidden evidence and incorrect nonempty results on expected abstention cases. Baseline and candidate case identity must match. Qualification fails on leaks, unacceptable regression or recall below floor. It records report digests and decisions, but never auto-promotes code, permissions, prompts or models. Real deployment qualification needs representative datasets, held-out splits, independent review and statistically defensible thresholds.

The simulator compares three queue policies on identical synthetic topologically ordered jobs under crew capacity, budgets and dependencies. It reports cost, completion value, deadlines and trace. It is deterministic and pure; the simulator is not a live multi-agent civilization, trading system or evidence of real-world efficiency improvement.

## PostgreSQL boundary proof

The migration under infra/postgres is deliberately separate from the runtime. It demonstrates database RLS tied to the authenticated session login via an operator-owned mapping. Caller-set tenant variables have no authority. Mapping and update/delete privileges are not granted. An unmapped login sees no records. The CI service tests cross-tenant read and insert resistance in disposable PostgreSQL 16.

The proof is not a complete Postgres port: schema parity, transaction service, migration tooling, operational credential provisioning, audit mechanisms, performance and cluster recovery are required before adoption. Tenant database credentials represent a trusted application connection, not direct end-user access.

## API additions

| Endpoint | Body |
|---|---|
| /v1/context/hybrid | query, optional max_chars, limit |
| /v1/graph/explore | subject, optional max_depth, max_edges |
| /v1/approval/request | approval_id, service, payload, optional ttl_seconds |
| /v1/approval/decide | approval_id, approve, reviewed_payload when approving |
| /v1/service/invoke | original fields plus optional approval_id, task_id, fence |
| /v1/tasks/renew | task_id, fence, optional lease_seconds |
| /v1/tasks/cancel | task_id, reason |
| /v1/audit/snapshot | optional through (sealed event sequence) |
| /v1/ops/summary | empty object (privileged aggregate status) |

The fixed extract-terms service requires both request approval and an active worker lease. All external service integrations remain disabled. The original checksum and word-count capabilities are fixed subprocess functions. The API does not expose backup, witness keys, raw journal contents, simulation or evaluation administration; these are offline Python operations.

## Verification and remaining production gates

Run python -m unittest discover -s tests -v, python -m file_system demo, and python -m compileall -q file_system. GitHub CI additionally checks Python 3.11/3.12/3.13 and the disposable Postgres migration tests. Local test results alone do not validate the PostgreSQL experiment.

Remaining: actual distributed service, indexed vector store, neural model adapters with credentials, benchmark-driven latency/throughput, hardened sandbox, encryption/retention policy, external trust evidence, automated model feedback, production UI, deploy orchestration, independent security review and recovery drills at representative scale.
