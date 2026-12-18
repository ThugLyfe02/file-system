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

## Phase 7: effects and multi-scenario qualification

Effects are disabled unless the server is configured with all three:
`--effect-db PATH --effect-key PRIVATE_BINARY_KEY --effect-sink-id NAME`.
The target must use a separate database. The private key must contain at
least 32 bytes and must not be group/world accessible.

| POST path | Arguments | Roles |
|---|---|---|
| /v1/effects/enqueue | effect_id, task_id, fence, payload, approval_id, optional ttl_seconds | agent |
| /v1/effects/status | effect_id | owner agent, admin, reviewer, orchestrator |
| /v1/effects/dispatch | effect_id, optional lease_seconds | admin, orchestrator |
| /v1/effects/contain | effect_id, reason | admin, reviewer, orchestrator |
| /v1/effects/reconcile | effect_id, reason | independent admin or reviewer |
| /v1/qualification/register | qualification_id, experiment_id, cases, optional trials | independent admin or reviewer |
| /v1/qualification/evaluate | qualification_id, spec_hash, seed, reason | distinct admin or reviewer |
| /v1/qualification/status | qualification_id | admin, reviewer, orchestrator |

The existing approval endpoint must bind the effect-local service and exact
envelope (see Phase 7). The general service gateway cannot dispatch this
target. The existing RSI start endpoint accepts an optional qualification_id;
it is required for strict tenants. Ops summary includes effects and
qualification state counts. Rebuild is deliberately offline-only.

## Phase 8: prospective reliability and recovery intelligence

| POST path | Arguments | Roles |
|---|---|---|
| /v1/forecast/capture | batch_id, crew | admin, orchestrator |
| /v1/forecast/settle | batch_id, spec_hash | independent admin, reviewer |
| /v1/forecast/invalidate | batch_id, spec_hash | independent admin, reviewer, proven clock regression |
| /v1/forecast/status | batch_id | admin, reviewer, orchestrator |
| /v1/forecast/calibration | crew | admin, reviewer, orchestrator |
| /v1/healing/immunity | optional limit, near_seconds | admin, reviewer, orchestrator |
| /v1/rsi/impact | rollout_id, optional max_gap_seconds | admin, reviewer, orchestrator |
| /v1/effects/audit | optional limit | admin, reviewer; configured local effect sink |

All outputs are tenant scoped. Forecast scores and matched RSI reports are
advisory; no automatic production policy change follows. Quorum signing,
certificate validation and reconstruction are offline Python APIs only.
See [Phase 8](PHASE8.md).

## Phase 9: prospective research and recovery fitness

| POST path | Arguments | Roles |
|---|---|---|
| /v1/shadow/register | study_id, crew, optional cohorts, min_samples, ttl_seconds | admin, orchestrator |
| /v1/shadow/approve | study_id, spec_hash | independent admin, reviewer |
| /v1/shadow/close | study_id, spec_hash, reason | separate evaluator admin, reviewer |
| /v1/shadow/status | study_id | admin, reviewer, orchestrator |
| /v1/drills/register | drill_id, optional variants | admin, orchestrator |
| /v1/drills/evaluate | drill_id, spec_hash, reason | independent admin, reviewer |
| /v1/drills/status | drill_id | admin, reviewer, orchestrator |
| /v1/genome/propose | genome_id, crew, attempt, drill_id | admin, orchestrator |
| /v1/genome/review | genome_id, spec_hash, accept, reason | independent admin, reviewer |
| /v1/genome/status | genome_id | admin, reviewer, orchestrator |
| /v1/knowledge/temporal-diff | paths, before, after, optional limit | admin, reviewer, orchestrator |
| /v1/research/propose | portfolio_id, crews, budget, costs, optional crew_limits | admin, orchestrator |
| /v1/research/review | portfolio_id, spec_hash, accept, reason | independent admin, reviewer |
| /v1/research/status | portfolio_id | admin, reviewer, orchestrator |

Shadow cohorts attach automatically during forecast capture while a study is
active. Existing RSI start takes optional drill_id, pinning separate qualified
recovery evidence. No recommendation or endorsement automatically dispatches
work or changes an operator's authority. See [Phase 9](PHASE9.md).

## Phase 10 — Institutional learning

| Endpoint | Body fields | Roles |
|---|---|---|
| /v1/lineage/history | crew | admin, reviewer, orchestrator |
| /v1/lineage/propose | review_id, rollout_id | admin, orchestrator |
| /v1/lineage/review | review_id, spec_hash, accept, reason | independent admin, reviewer |
| /v1/lineage/status | review_id | admin, reviewer, orchestrator |
| /v1/decision/opportunity | task_id, optional fence | admin, reviewer, orchestrator |
| /v1/decision/opportunity-cohort | crew, optional max_claims | admin, reviewer, orchestrator |
| /v1/knowledge/survival | paths, optional through | admin, reviewer, orchestrator |
| /v1/fitness/register | study_id, crew, hypothesis, optional duration_seconds, min_claims | admin, orchestrator |
| /v1/fitness/evaluate | study_id, spec_hash | independent admin, reviewer |
| /v1/fitness/status | study_id | admin, reviewer, orchestrator |
| /v1/research/diagnostics | crew, optional history_size | admin, reviewer, orchestrator |

RSI start accepts optional lineage_review_id for a reviewed immediate predecessor
with fresh post-terminal baseline attempts. Reports are evidence only and do
not substitute for deployment approvals. See [Phase 10](PHASE10.md).

## Phase 11 — Evidence-directed resilience

| Endpoint | Body fields | Roles |
|---|---|---|
| /v1/healing/experience | optional crew, through, horizon_seconds, limit | admin, reviewer, orchestrator |
| /v1/knowledge/maintenance-preview | costs (path-to-cost map), budget, optional through | admin, reviewer, orchestrator |
| /v1/knowledge/maintenance-propose | portfolio_id, costs, budget | admin, orchestrator |
| /v1/knowledge/maintenance-review | portfolio_id, spec_hash, accept, reason | independent admin, reviewer |
| /v1/knowledge/maintenance-status | portfolio_id | admin, reviewer, orchestrator |
| /v1/fitness/attribution | study_id, optional min_per_profile | admin, reviewer, orchestrator |
| /v1/drills/cadence-compare | baseline_seconds, candidate_seconds | admin, reviewer, orchestrator |

All reports are advisory; no operational policy mutation is authorized by them.
See [Phase 11](PHASE11.md).

## Phase 12 — Intelligence accounting

| Endpoint | Body fields | Roles |
|---|---|---|
| /v1/debt/inspect | optional through, crew, limit | admin, reviewer, orchestrator |
| /v1/debt/compare | before, after, optional crew, limit | admin, reviewer, orchestrator |
| /v1/debt/triage | costs (debt-kind-to-effort map), budget, optional crew, through, limit | admin, reviewer, orchestrator |
| /v1/fitness/learning-yield | study_id, optional min_per_profile | admin, reviewer, orchestrator |
| /v1/rsi/persistence | crew, optional generations, min_per_profile | admin, reviewer, orchestrator |
| /v1/fitness/historical-replay | study_id, optional cohort, capacity_slots, budget, baseline, candidate | admin, reviewer, orchestrator |
| /v1/evidence/archive-measure | optional through | admin |

Only local pack/verify functions expose archive bytes to authorized callers.
No endpoint authorizes repairs, execution, deployment or live restoration.
See [Phase 12](PHASE12.md).

| Endpoint | Body fields | Roles |
|---|---|---|
| /v1/drills/recovery-tournament | cadences, optional max_worst_delay_seconds, max_total_sweeps | admin, reviewer, orchestrator |
