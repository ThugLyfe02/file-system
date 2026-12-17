# Reference API

All endpoints except GET /health use POST with an authenticated bearer token and JSON object. The caller's principal is supplied by the server identity directory. The following examples are request bodies, not credentials.

| Path | Body fields | Role considerations |
|---|---|---|
| /v1/memory/put | path, body, source, expected_version, optional ttl_seconds | Scoped writer; platform admin only |
| /v1/memory/read | path, optional version, optional review | Scope checked; review requires reviewer/admin |
| /v1/memory/promote | path, expected_version, reason | Independent reviewer/admin |
| /v1/context | query, optional max_chars, limit | Only current authorized trusted memory |
| /v1/facts/resolve | subject, predicate, optional valid_at_ns, known_at_ns | Authorized evidence only |
| /v1/trust/assess | subject, metrics, optional critical | Independent reviewer/admin |
| /v1/trust/get | optional subject | Self, or privileged read |
| /v1/budget/set | subject, units | Admin |
| /v1/tasks/submit | task_id, crew, payload, optional dependencies | Orchestrator/admin |
| /v1/tasks/claim | optional lease_seconds | Agent within its registered crew |
| /v1/tasks/complete | task_id, fence, result, optional failed | Current worker lease only |
| /v1/tasks/status | task_id | Worker, orchestrator, reviewer or admin |
| /v1/service/invoke | call_id, service, payload | Agent with current trust, service scope and budget |
| /v1/service/reconcile | call_id, evidence, outcome | Independent reviewer/admin |
| /v1/audit/events | optional after, limit | Reviewer/admin |
| /v1/audit/verify | empty object | Reviewer/admin |

Example staged memory: {"path":"/company/analyze/report","body":"reviewed report","source":"document:123","expected_version":0}. The response includes a version and digest. A different reviewer must promote that version before ordinary reads or context retrieval.

Temporal facts are stored as memory through the same approval flow. Use file_system.knowledge.fact_record to serialize a subject/predicate/value with valid-time bounds. Resolution returns supported, conflicted or unknown and evidence references. A supported result means the visible approved records agree, not that the claim is objectively true.

Trust metrics are integers 0-100 named quality, reliability, efficiency, governance, collaboration. The gateway requires a score of at least 60, a service-specific trust tier, and assessment freshness within 24 hours.

Response statuses: 200 success, 400 invalid request, 401 missing/invalid credentials, 403 forbidden, 404 unknown route, 409 conflict, 413 size limit, 500 internal/integrity error. Error responses intentionally omit sensitive resource details.

Checkpoint keys are never accepted by the HTTP endpoint. Use Kernel.checkpoint and Kernel.verify offline with independently protected key and checkpoint material.

## Phase 4 control plane

See [Phase 4](PHASE4.md) for the explicit agent manifest, performance, memory
consolidation, freshness and capability endpoints, parameter contracts, authorization
rules and rollout steps. Offline federation is deliberately not exposed over HTTP.

## Phase 5 intelligence control plane

See [Phase 5](PHASE5.md) for experiment, independent qualification, repair,
decision reconstruction, policy verification, governance warning and robust
allocation contracts. All simulation, allocation and policy evaluation routes
are non-effectful; operator mutation routes still use independent review.

## Phase 6 runtime improvement and healing

See [Phase 6](PHASE6.md) for RSI activation/promotion/rollback, healing sweep,
incident review, recovery verification, circuit status, workload calibration,
interventions, policy mutation and knowledge-health endpoints. Decision and
aggregate learning signatures are deliberately offline APIs. No key upload or
external execution endpoint is added.
