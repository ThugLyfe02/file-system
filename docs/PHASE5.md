# Phase 5 — evidence-governed intelligence optimization

Phase 5 extends the GML memory, crew execution, VIBE and governed adaptation
reference with reproducible optimization experiments, independently reviewed
repair, temporal reconstruction, policy testing and robust planning. No component
can independently deploy a policy, increase an actual budget or initiate an
external effect.

## Paired counterfactual scheduler

POST /v1/experiments/compare accepts scenario, baseline, candidate, seed,
and trials (32–512). Policies: fifo, density, deadline, risk-adjusted.
Scenario fields:

- jobs: 1–64 topologically ordered objects with id, crew, duration, jitter,
  units, value, success_ppm, deadline (integer or null), depends (list).
- capacity: crew to concurrent slots, 1–16 per crew.
- budget: hard cumulative resource ceiling.
- shock_ppm: common-mode delay shock probability in parts per million.
- shock_multiplier: duration multiplier, 1–8.

Each trial draws exogenous job durations and outcomes keyed by seed, trial,
job identity and draw type. The candidate and baseline face the identical
world, including shared delay shocks; a scheduler never receives realized
future outcomes. Work that fails charges its resource cost and blocks its
dependents. Late successful work contributes no on-time utility. The result
includes paired value deltas, wins/losses/ties, empirical worst-decile outcomes,
cost, failures, deadline misses and reproducibility digests. These are simulated
observations, not estimates calibrated to real task distributions.

The fixed acceptance gate requires strictly better mean utility, no paired
worst-decile or absolute worst-decile regression, no mean cost, deadline or
failure regression. It cannot be weakened by a caller. Results can reject
a candidate even when mean value improves. Counterfactuals never reserve
live budgets or call external systems.

## Governed improvement lifecycle

- /v1/improvement/propose: experiment_id, scenario, baseline, candidate, seed,
  trials; an administrator or orchestrator records development results.
- /v1/improvement/get: experiment_id; displays exact input and digest.
- /v1/improvement/qualify: experiment_id, spec_hash, independently selected
  holdout_seed, reason. A distinct reviewer recomputes the development
  results and runs a new set of random trials against the same scenario.
  Both gates must pass. One terminal review per experiment.
- /v1/improvement/endorse: experiment_id, report_hash, reason; a third
  administrator may endorse a qualified recommendation only.

The holdout changes the random draws, not the scenario population, and is
not guaranteed hidden from an operator. Real-world qualification demands
separate representative workloads, externally controlled datasets, adversarial
cases and change-management approvals. Endorsement is advisory and never
updates runtime scheduling or authorization. No claims of online RL or
automatic self-modifying code.

## Repair desk

The repair scan is read-only and cursor-paginated: /v1/repair/scan
(after, limit). It identifies stale consolidations and distinguishes repairable
from abstention. /v1/repair/preview accepts path and provides a proposed exact
replacement lineage only if all original literal excerpts still occur in current
trusted source versions. When the literal claim changes, a source is itself
invalid, or the original derivative is expired, the desk abstains.

An administrator or orchestrator calls /v1/repair/propose with repair_id,
path and reason. A different reviewer calls /v1/repair/review with repair_id,
spec_hash, approve and reason. Rechecks and publication are atomic: changes
since proposal invalidate the review. Approval creates an immutable new
trusted consolidation version; the previous digest is retained in the body.
Source and original expiry limits are preserved. Literal matching alone does
not establish unchanged meaning (e.g. a new negation or caveat); the human
review must consider context before approving. No claim is auto-generated.

## Temporal evidence and decision reconstruction

- /v1/memory/reconstruct: path, optional through. A privileged read-only
  metadata reconstruction uses a verified sealed projection cursor and
  evaluates lineage freshness at that event's recorded time, not wall clock
  time now. Personal namespace rules still apply. Raw text is not returned.
- /v1/decisions/explain: task_id, optional through, max_nodes. Replays sealed
  task, plan, evidence and review projections and attaches exact lifecycle
  audit event digests. Returns typed nodes and edges for declared dependencies,
  materialized plans, cited revisions and reviewed outcomes. Truncation is
  explicit. These are recorded relationships, not proof that a particular
  action caused an outcome in an interventionist statistical sense.

Lease claim, renewal, successful completion and task-bound gateway reservations
revalidate approved plan evidence. A stale reference prevents publication of
a successful task completion; an agent may report failure. The running task
can be canceled or expire under existing recovery rules.

## Policy test bench

/v1/policy/evaluate accepts manifest and explicit probes: operation, resource,
expect. It statically checks namespace and registry intersections, identifies
effective prefix expansions, removed scopes, redundant prefixes, unsupported
services and providers, and automatically tests denied segment siblings,
cross-crew, cross-tenant and privileged namespaces. This is a bounded check,
not a formal proof of all program paths. /v1/policy/effective dry-runs the
actual current manifest, crew and hold state for a subject. It does not assert
budget, approval, trust, capability or lease eligibility. Neither endpoint
modifies a policy. Production manifest activation remains independently reviewed.

## Resource allocation and warning indicators

/v1/allocation/robust takes options (1–18), budget, scenario_ids (1–8),
optional crew_limits. Each option has id, crew, cost (upper bound), utility
(a signed integer for each scenario), depends and eligible (boolean). Exact
enumeration finds the dependency-closed feasible selection maximizing minimum
scenario utility, then total utility, then minimizing cost. Empty allocation
is available if risk outweighs reward. It reports feasible leaf counts and
input digests. It cannot allocate live compute. Larger portfolios need a
separately validated solver; utility inputs are operator-supplied assumptions.

/v1/performance/signals takes subject and days (1–14). It compares independently
reviewed outcomes across two equal time windows. A drop of at least ten points
in quality, governance or reliability triggers an observed deterioration signal
only with at least three reviews per window. It also reports recent violations,
review gaps, expired leases and existing holds. This is a transparent indicator,
not a calibrated prediction or automatic suspension.

## Distributed execution proof

PostgreSQL migration 003 extends the independent fs_queue reference with
tenant-scoped immutable dependency edges, semantic idempotency on exact job
specifications, completed-parent admission checks and recursive failed-ancestor
blocking. SKIP LOCKED and fence-based leases remain in place. Existing queue
APIs remain compatible. CI exercises the new migration, legacy queue tests,
cross-tenant/duplicate/dependency rejection and simultaneous session claims.

The PostgreSQL queue is still an independent proof: it does not share the
SQLite kernel's authorization/projection transaction. Do not deploy the two
stores as if they provided atomic cross-store execution. Production migration
requires a single transactional storage contract, database roles, verified
migration/recovery testing and operational approval.

## Operations and integrity

Improvement and repair records are part of the sealed projection journal.
All new HTTP routes reuse the existing authenticated identity and role checker.
Synthetic experiments and allocation are pure. New tests cover deterministic
worlds, abstention, negative outcomes, tenant isolation, review races, repair
races, scope expansion, historic evidence, stale running tasks and risk signals.

The next qualification gate is a representative corpus of workloads, independent
holdouts, real performance calibration, production storage integration and a
security review. The original architecture's intended billing and full autonomous
deployment are deliberately not activated by these experimental components.
