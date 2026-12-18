# Architecture decisions

## Separation of durable state from file presentation
Logical paths are not host filesystem paths. The reference store keeps versioned rows in SQLite and exposes logical files through a service boundary. No path is passed to a host open() call. SQLite transactions atomically commit mutations and corresponding audit events. All stored state is tenant-keyed.

## Memory zones
Platform (admin-authored policy data), audit (dedicated append-only API), company (crew scope), personal (owner/admin), customers (tenant scope), team (per-person), monitoring (tenant scoped). A new memory version defaults to quarantine except administrator-authored platform data. Promotion creates a separate version, never overwrites the original. TTL hides expired data but does not erase it.

## Knowledge and temporal semantics
Each visible record carries source, author, version and digest. Context excludes quarantined, expired and unauthorized revisions. Lexical matching is deterministic. Temporal facts support valid time and observed time. Resolution never picks a winner merely because a contradictory value has more copies. Missing or conflicting facts require review.

## Governance model
An authenticated principal has tenant, subject, role and crew. Authorization is independent of trust. Five dimensions contribute 30/20/20/15/15 percent to evaluation. Critical or low governance sets the score to zero. High trust cannot expand the allowlist. Evaluations must be independently supplied and fresh for gateway calls. Constitutional policy is implemented in code; stored policy text is not automatically executable.

## Workflow model
An orchestrator creates tasks with dependencies on already created tenant-local tasks, preventing cycles. A crew worker claims a task under a time-bound lease; a monotonic fencing number rejects stale commits. Three expired attempts terminate a task. Failed parents block dependent tasks when polled. Tasks do not run arbitrary code by themselves. External side effects must separately use the gateway and adapter-level idempotency.

## Service model
A trusted process configures adapters. Each adapter has an explicit crew allowlist, cost and required trust tier. A reservation is committed before dispatch; the result is committed afterward. Duplicate completed calls return the original result. Uncertain effects are not automatically repeated. A dispatch crash leaving a reserved row requires offline resolution; the online reconciliation endpoint only settles indeterminate rows.

## Audit model
Every mutation emits a tenant-local event linked to the previous event hash. Memory verification compares each stored version with its evidence. A separately retained HMAC checkpoint authenticates a previously observed ledger prefix. This does not provide public-key nonrepudiation or proof against compromise of the signer. Operational projections other than memory do not yet have full replay verification.

## Mapping to seven-layer design
| Layer | Initial implementation |
|---|---|
| Experience | CLI and authenticated JSON API |
| Pipelines | Persistent dependency DAG and crew claim/complete |
| Capabilities | Context, fact resolution, review, local service adapters |
| Runtime | Worker protocol and leases; model execution not included |
| Memory | Versioned logical filesystem, provenance and temporal facts |
| API tree | Scoped gateway, reservations, service registry |
| Infrastructure | Local SQLite WAL and CI; cluster infrastructure deferred |
