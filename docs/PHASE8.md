# Phase 8 — prospective intelligence and independent operational truth

This phase connects the existing bounded RSI, ledger, effect outbox and
healing capabilities. It adds actual prospective measurement, historical
incident signatures, a complete dependency analysis, offline multi-witness
certificates, cross-domain receipt integrity inspection and factual RSI
outcome diagnostics. None is authorized to expand agent permissions or
automatically dispatch a side effect.

## 1. Reliability observatory

The forecast target is precise: **no successful completion at the captured
task fence within 300 seconds**. It is not the probability of a cyberattack,
the failure probability of an entire system, or the probability that a retry
will fail.

The tenant-scoped forecast API captures every currently running,
unexpired, previously uncaptured attempt in a crew, up to 128 members.
If the cohort is too large it abstains instead of silently sampling.
One pending cohort per crew and one membership per task/fence prevent
duplicate counting. The snapshot pins its ledger cutoff, feature values,
training batch report digests, predictions and outcome deadline.

The prediction algorithm is intentionally small and auditable:

- A beta-smoothed historical miss frequency provides the reference.
- Features are retry status, time remaining on the lease (three bands),
  and presence of task dependencies.
- An exact feature stratum has eight pseudo-observations at the reference
  frequency, preventing small groups from dominating the estimate.
- Less than 20 historical observations or five stratum observations marks
  the estimate unsupported. It is not actionable confidence.
- The next batch trains only from already settled earlier batches, never
  from future labels. A bounded 2,048-member history includes whole cohorts.

A distinct reviewer settles only after the horizon. The event ledger
determines the result at the original fence; a later successful retry
does not rewrite the previous attempt's label. Missing completion,
failure and cancellation are misses for this specific endpoint, not
necessarily evidence of a malfunction. The system detects nonmonotonic
event time and refuses to attribute outcomes. An independent reviewer
may invalidate on actual immutable clock-regression evidence only;
membership remains pinned and the batch is excluded from training.

Brier loss, reference-model loss, relative skill, calibration bins and
support coverage are returned. A descriptive readiness result needs at
least 50 supported observations in at least three cohorts before comparing
the model with the reference. It does not establish statistical significance;
workload correlation, observation selection and intervention effects remain.

No risk threshold can trigger dispatch, rollback, restart or authority
changes. Prediction is distinct from the existing factual watchdog.

## 2. Incident immunity memory and blast radius

The tenant DAG is reconstructed from verified task projections; invalid
edges or cycles are rejected. The complete analysis is capped at 4,096
tasks. For each current relevant finding, the analyzer traverses the
downstream graph and counts each reachable descendant once, including
diamonds and convergent branches.

Potential operational issues include impending lease expiry, actual
expired leases, exhausted retries, stale evidence, failed prerequisites
and terminal task failures. Existing task-bound dispatch evidence is
consulted; a potentially irreversible effect receives higher investigative
priority than an ordinary retry. The rank is deterministic and explicit:
bound dispatch, active descendants, matching incident frequency, then
stable identifiers.

The signature contains crew, observed reason, attempt band, and whether
bound dispatch evidence exists. It deliberately excludes raw task content
and does not generalize across tenants. Recent historical recovery events
are separately identified because incident closure is not proof of recovery.
Recovery claims bind the original independent recovery event digest.
The report includes historical evidence references without treating similar
incidents as proven root causes.

This is advisory reachability, not a probabilistic cascade model. A current
edge does not establish that a downstream business outcome will fail;
the count is an upper bound on dependency reach.

## 3. Offline independent witness quorum

The quorum module uses independently provisioned Ed25519 witness public keys
and a pinned threshold roster. For N witnesses with f expected Byzantine
faults, admission requires 2q > N+f and q <= N-f. The test roster uses four
witnesses, threshold three, tolerated faults one. This provides honest
intersection under the stated assumptions, not availability during arbitrary
network partitions.

Each witness validates the full source ledger and projections, then
transactionally pins a tenant's high-water head in its own SQLite store
before returning a signed vote. It refuses a shorter history or an extension
that does not contain its exact earlier digest. Repeated votes for the same
head return the same signed object. The vote includes pinned roster identity,
witness identity, current head and previous head.

Certificates require distinct signers of one exact tenant/sequence/digest,
with independently pinned public keys. A certificate pair at the same height
with different digests identifies overlapping double-signers. Different
heights require an actual prefix proof; the comparison does not infer a fork
just from differing heads.

Offline quorum reconstruction:

    from file_system.restore import rebuild_quorum
    report = rebuild_quorum(source, quarantine_destination, admin,
                            certificate=externally_pinned_certificate,
                            roster=independent_roster)

The existing HMAC checkpoint API remains compatible. Reconstruction now
reports a digest over actual replayed rows rather than only table counts.
No destination overwrite, live cutover, receipt replay or key migration
occurs. The restored file remains an operationally quarantined copy.

This is a certificate protocol, not a distributed consensus network. The
trusted operator must independently protect witness stores, prevent cloning
and rollback, retain the pinned roster and expected certificate externally,
and coordinate old worker fencing before cutover. Running all witnesses on
one machine does not establish independent failure domains. No private
witness keys are accepted by the HTTP API.

## 4. Effect-domain recovery inspector

A read-only audit compares the verified kernel effect inventory against an
independent target snapshot, validates authenticated receipts and highlights:

- confirmed kernel effect with missing target receipt;
- contradictory terminal receipts or request bindings;
- receipt on an allegedly undispatched effect;
- an orphan target receipt;
- a pending or ambiguous outcome requiring reconciliation;
- a target configuration that differs from the original authorization.

The entire tenant inventory is required up to the configured limit. The
report includes both inventory counts and a canonical receipt digest, but
does not send, seal, or modify any effects. Because the two snapshots are
not globally atomic, the operator must quiesce both stores before
interpreting a discrepancy as a durable cutover blocker.

The local effect target is still a digest-only reference adapter. This is
recovery inspection, not replicated effect execution or exactly-once
semantics across arbitrary vendors.

## 5. Factual RSI matched diagnostics

The impact endpoint matches actual scheduler-exposed task attempts with
distinct non-exposed, first-attempt tasks in the same crew. Matching uses
pre-outcome structural risk, unit bands, dependency status, and nearest
claim time subject to a declared maximum gap. No task outcome is used to
select controls. The complete candidate pool is bounded at 1,024 claims.

The report exposes matched and unmatched counts, original claim and review
digests and per-metric observed differences. Every unmatched or unreviewed
exposure contributes the full possible -100 to +100 difference in the
missing-outcome sensitivity interval. No unfavorable missing outcomes
are silently removed from the denominator.

The analysis is explicitly observational. It cannot establish causality or
serve as a promotion gate. Unmeasured confounding, temporal drift, different
task difficulty, shared capacity and interference between tasks remain.
A properly randomized workload-level experiment with isolated resources is
a later production milestone.

## 6. Verification and remaining boundaries

Tests cover pre-outcome capture, subsequent label attribution, sparse
evidence, duplicate membership, wrong roles, clock rollback, later fence
completion, bounded DAG diamond reachability, recovered versus merely
closed incidents, quorum signatures and honest-intersection thresholds,
witness concurrency and persistence, same-height incompatible histories,
explicit double-signing evidence, witnessed corruption reconstruction,
missing and orphan receipts, and unmatched outcome sensitivity.

The read-only console now includes actual cohort, effect, and qualification
state counts. The browser smoke fixture captures a real pending cohort
and verifies disconnect clears its rendered state.

Remaining milestones include replicated target persistence with independent
failure domains, external witness quorum deployment, workload-cluster
randomized causal evaluation, calibrated production time-to-event forecasting,
closed-loop remediation experiments with human approval, and unified
PostgreSQL persistence. No such production deployment is claimed here.
