# Phase 6 — bounded recursive improvement and self-healing

Phase 6 introduces a runtime adaptation loop and transactional recovery controls,
rather than treating improvement as an advisory report. No arbitrary executable
mutation, network connector, credential, permission, budget increase, or external
effect is unlocked by an RSI trial. The implementation remains a self-hosted
reference kernel with SQLite state; the PostgreSQL queue proof is separate.

## 1. Recursive scheduling improvement

The Phase 5 independently reviewed and endorsed experiment is required but is
insufficient by itself. Phase 6 permits precisely one implemented scheduler
change: task-id ordering to approved-plan value density, for a single crew.

POST /v1/rsi/start accepts rollout_id, experiment_id, crew, canary_claims (3–12),
promoted_claims (3–100), max_pending (1–3), ttl_seconds (60–86400), and predecessor
(optional for the first generation, required thereafter). Only an administrator
distinct from the experiment author and reviewer may start it. The experiment
must be endorsed, the crew must have at least three recent reviewed **committed
plan** tasks outside any prior rollout, and the experiment ID can be consumed
only once. Baseline evidence is pinned with its metric means, task fences and
review evidence digests. A new generation needs the latest predecessor and new
baseline outcome evidence; the previous generation's recorded outcome digest
is bound into its specification.

The runner uses value and cost only from the immutable independently approved
plan, not arbitrary task payloads or agent-supplied priorities. It preserves
non-plan task positions and existing retry ordering, and does not bypass task
dependencies, scopes, or freshness checks. The candidate may receive a bounded
number of new plan claims. If the pending review limit or stage claim limit is
reached, normal ordering continues without a candidate exposure. Candidate
exposure and actual claim are recorded in the same transaction, under the exact
task lease fence.

POST /v1/rsi/status returns the exact rollout digest and current observed
outcome digest. POST /v1/rsi/promote takes rollout_id, spec_hash,
observation_hash. A separate administrator/reviewer (not the experiment author,
reviewer, or rollout starter) can promote only if the entire canary sample has
completed and is independently reviewed, with no unresolved faults. The rollout
starter cannot submit qualifying canary reviews. Promotion still has a finite
claim count, TTL, and pending-review ceiling.

The watchdog automatically reverts to normal ordering when a sample fails,
is canceled/blocked, loses its fence, expires, has stale plan evidence, is held,
or records a governance finding, quality below 70 or governance below 80.
With at least three reviewed samples within each stage, any quality,
reliability, governance or efficiency mean more than five points below pinned
baseline triggers rollback. Promotion is not statistical proof of superiority.
At the end of a successful bounded promoted epoch, normal ordering resumes.
POST /v1/rsi/stop (rollout_id, reason) permits manual rollback.
No trust or access privileges are inherited from a prior generation.

Claim, complete, cancel, review and the watchdog trigger in-transaction
checks. Expiry is enforced when an operation touches the crew or a watchdog
tick runs; there is no independent always-on timer unless an operator runs
the watchdog. A denied or unreviewed candidate never changes production code.
The synthetic simulator's FIFO input order is not necessarily identical to
live task-id order; the actual canary gate is therefore separate.

## 2. Self-healing, recovery evidence and crash safety

POST /v1/healing/sweep takes limit (1–128), optional after cursor. A privileged
operator can run a periodic tenant watchdog on the trusted host:

    python -m file_system heal --database /private/kernel.db --tenant alpha --subject watchdog --iterations 0 --interval 30

This command runs with trusted local database access and an explicit tenant/actor,
not the remote HTTP identity service. Use a dedicated operator identity, supervised
process and protected database path. It is not launched automatically.

The watchdog:
- Evaluates live RSI guardrails before and after recovery.
- Recovers expired leases transactionally, with compare-and-set fence validation.
- Requeues only when no recorded task-bound dispatch or conservatively attributed
  unbound worker dispatch/inference after the claim exists. Can over-contain when
  a worker runs unrelated work concurrently. It does not prove the absence of
  unrecorded external effects; external side-effect adapters are not enabled.
- Fences and blocks expired tasks with potentially effectful reservations. No retry
  occurs, even if a recorded task-bound service had completed successfully.
- Marks exhausted retries failed and persists the outcome for review.
- Fences tasks with stale source evidence or failed dependencies; propagates
  containment through subsequent bounded sweep pages.
- Escalates indeterminate service/model runs and stale reservations, without
  pretending an unknown external outcome is known.

Each incident is deduplicated by tenant, kind, resource, original fence and
reason, carries a sealed evidence digest, and appears in /v1/healing/incidents.
Recovery action and audit evidence commit together; restart and concurrent
watchdogs cannot requeue the same expired lease twice.
Containment is not successful recovery. /v1/healing/verify-recovery
(incident_id, evidence_hash) requires a later fenced successful completion,
independent outcome review and no stale evidence or governance violation to mark
a requeue recovered. /v1/healing/close (incident_id, evidence_hash, reason)
requires independent authority, verified recovery for requeue incidents, and
actual terminal disposition of recorded uncertain calls.

For ambiguous reserved operations, /v1/healing/attest-shutdown accepts kind
(calls or model_runs), resource and reason. This requires independent human
attestation that the worker is stopped; the application does not kill the
process or independently prove this assertion. It moves the reservation only
to indeterminate. Service reconciliation uses the existing gateway endpoint;
inference reconciliation uses /v1/healing/reconcile-inference (run_id,
outcome=no_effect|abandoned, evidence). No automatic refund, new request,
or effect replay is permitted. Closing an incident does not restart a fenced
task; a new independently reviewed plan is required.

## 3. Persistent adapter circuit breakers

Service and inference dispatch transactions share a tenant-scoped breaker
table. Two failures within five minutes (without an intervening successful
closed-state request) open a circuit for thirty seconds. A stale unresolved
reservation blocks new requests on that adapter regardless of cooldown.
Once eligible, only one new otherwise-authorized request can become a
half-open probe, atomically with budget/approval/capability reservation.
Successful matching completion closes the circuit; failure reopens it. A late
success from a request started before the breaker opened cannot close it.
A crashed half-open reservation requires the same independent shutdown and
reconciliation workflow. No retry is scheduled by the breaker.
GET-equivalent POST /v1/healing/circuits returns current tenant breaker state.

## 4. Workload twin, interventions and blind spots

/v1/twin/profile (through, limit) constructs a metadata-only workload profile
from sealed reviewed outcomes at a historical cursor. The chronological
calibration/holdout split never separates equal timestamps. Each crew requires
at least three observations per partition; small partitions explicitly abstain.
It is observational, with selection bias and unreviewed outcomes not modeled.

/v1/twin/intervene accepts the Phase 5 scenario, intervention, policy, seed and
trials. An explicit capacity, budget or common-shock intervention is evaluated
against identical paired exogenous draw streams. Effects are model-relative,
not real-world causal identification.

/v1/knowledge/health accepts an explicit authorized path set and optional
expected_facts (subject/predicate pairs). Reports missing, untrusted, stale
and conflicted records, explicit coverage gaps, and review-due indicators from
at least three actual trusted-body revision intervals. It does not infer facts
outside the selected path set or claim a calibrated decay distribution.

## 5. Policy mutation and verifiable decisions

/v1/policy/mutate freezes the baseline's explicit and generated probe oracle,
injects bounded prefix, service, provider, namespace and capability mutations,
and reports killed and surviving mutations without affecting the real policy.
Surviving mutants show probe gaps, not necessarily exploitation. The baseline
must already pass, and the oracle is capped.

Offline file_system.decision_attestation.sign/verify binds an untruncated
historical decision trace to an Ed25519 signature, tenant, task, sealed cursor,
key fingerprint and trace digest. Verification requires an independently
pinned key and replays the recorded history. Private signing keys never enter
the HTTP API. A signature attests recorded evidence, not factual accuracy or
causal truth.

## 6. Multi-organization aggregate learning

Offline file_system.federated_learning.LearningExchange exports terminal RSI
rollout aggregate metrics only (at least three reviewed outcomes), with no
task IDs, user identities, raw data or per-task scores. The recipient, issuer,
bundle identity, lifespan and content are signed using a distinct Ed25519
domain. A receiver uses an independently pinned public key, rejects replay,
and imports to quarantine. Independent local review cannot activate a
scheduler or change local authorization. Aggregates may still reveal business
performance or small-cohort information; operators must approve export purpose,
use encrypted transport and apply additional privacy controls where required.

## 7. Verification and remaining boundaries

All persistent rollout, exposure, incident, circuit and aggregate-exchange
records participate in the sealed projection journal. The operator console
includes their lifecycle counts. Tests exercise real scheduling order changes,
independent promotion, automatic rollback, generation chaining, concurrent
watchdogs, process termination immediately after durable reservation,
single-flight recovery probes, pinned signatures, historical splits, mutation
survival and knowledge coverage.

Remaining gates: full unified PostgreSQL kernel migration and transactional
service outbox, production workload calibration, statistically powered
randomized assignment, fault injection against real adapters, managed key
rotation, privacy review and independent formal assurance. No autonomous code
rewriting, unrestricted self-improvement, production rollout or network
federation is claimed.
