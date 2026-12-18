# Phase 11 — Evidence-directed institutional resilience

Phase 11 builds on the existing sealed projection ledger, lease watchdog,
independently reviewed recovery, lineage, memory survival and fitness windows.
Each new recommendation is descriptive and bounded. No additional authority,
external replay or automatic production policy change is introduced.

## Incident experience registry

The existing incident desk is an operational state view. This new experience
analysis is a historical view of complete incident cohorts at a sealed cursor.

For every incident, reconstruct and validate:
- deterministic incident identity, opening event and evidence digest;
- original independently reviewed recovery proof from the sealed transaction;
- exact replacement fence and proof binding to the original task;
- closure evidence from its own sealed transaction;
- recovery latency, closure latency, and age at the requested cursor.

A later close does not erase or replace the original recovery proof. Closing a
contained incident is not equivalent to restoring the task. A recovered task
must have separately reviewed successful output at a later fence. A caller
cannot insert assumed recovery times or omit failed observations.

Cohort semantics:
- The horizon denominator contains every effect-free retry incident old enough
  to have reached the specified horizon, including unresolved incidents.
- The numerator contains those with independently verified recovery within
  that horizon. Report distinct tasks too, because one task may have several
  incidents and the observations are not independent.
- A Kaplan–Meier curve describes time to verified recovery using current
  unverified incidents as censored observations. This is not time to first
  containment or a calibrated prediction of future recovery.
- Group by exact kind, crew, reason, attempt and dispatch-bound status. Group
  identity omits task payloads and source content. The report may expose task
  identifiers to the existing privileged operational roles.

The analysis requires complete populations up to 1,024 incidents and 4,096
incident events, with explicit response truncation markers. Historical cursor
reconstruction excludes later transitions. Groups and individual records are
limited independently only after computing full observed summaries.

## Knowledge maintenance resource allocation

The review portfolio joins four previously separate signals: trusted revision
survival, current historical provenance freshness, active plan evidence pins,
and caller-estimated review cost.

The user explicitly chooses one to sixteen authorized paths and gives integer
review costs. At the sealed cursor, the preview resolves visible downstream
consolidations, then inventories queued and running tasks that cite these paths.
It reports both evidence exposure and stale pins. The result never claims that
refreshing a source fixes old immutable plan pins, or that observed exposure
equals lost economic value.

A review is eligible if:
- the source is missing, expired, quarantined or provenance-stale;
- its empirical revision survival indicates review is due; or
- an active task has stale pinned evidence within the related visible paths.

An exact bounded subset optimizer prioritizes, lexicographically:
1. unique running tasks with stale evidence exposure;
2. unique active tasks with stale evidence exposure;
3. unique active tasks with evidence exposure;
4. number of eligible reviews;
5. lower estimated total cost, then stable path ordering.

Set unions prevent overlap inflation when multiple sources point to the same
consolidation or dependent task. A zero budget returns the empty allocation.
All 65,536 subsets are within the maximum search bound and infeasible branches
are pruned. No review cost is actually reserved or charged.

An optional proposed portfolio pins the evidence and digest in the projection
journal. A separate reviewer can accept or reject the exact spec. Acceptance
re-evaluates the reviewed population and allocation using the latest sealed
state and current clock, including TTL passage without a new event. Benign age
changes alone do not invalidate the portfolio, but changed revision identity,
review cadence, eligibility, task coverage or cost allocation does. The
proposal expires after 24 hours. Authorization is checked for chosen paths and
the visible related paths captured in an existing portfolio.

Review has no execution authority: a worker still needs a separately governed
workflow and appropriate source review or new plan.

## Workload-stratified architecture fitness

Phase 10 prospectively registers a fixed baseline/candidate time window. A
positive aggregate difference may reflect a changing workload rather than
improved operation. The attribution report reconstructs both pinned cohorts
and independently verifies their digests before comparing outcomes.

Each independently approved plan attempt receives a fixed exact profile:
crew, reviewed risk class, declared units and value, dependency count,
evidence count and first-attempt indicator. Ordinary tasks lacking comparable
approved economics remain explicitly unsupported. No post-hoc bin-selection
or speculative counterfactual outcome is permitted.

For each profile, both sides must meet the requested minimum sample count,
have complete terminal and independent review evidence, and have no governance
incidents. Unsupported and incomplete profiles stay in the original claim
denominators. Compare exact rational per-profile metric differences and
standardize the common-support average using the combined observed claim
counts for those profiles. If only part of either original cohort is supported,
label partial overlap. If no overlap is available, abstain; do not manufacture a
number.

This comparison is descriptive standardization, not causal identification:
reviewers, workers, hidden complexity, temporal confounding and other
unrecorded workload characteristics may differ. Exact overlap is not
statistical equivalence. Reports never authorize RSI promotion.

## Watchdog cadence laboratory

The paired real-kernel lab creates isolated temporary SQLite databases for 12
fixed synthetic lease-expiry worlds: four lease durations crossed with three
initial tick phases. Each world starts one task, models an unavailable worker,
runs the actual bounded watchdog at a fixed cadence until requeue, checks the
old fence is rejected, claims from a separate worker, completes, reviews and
independently verifies recovery. The ledger is verified at the end.

Two distinct integer cadence settings (1–30 seconds) are compared on identical
worlds. Record delay, number of sweeps, time to completion, safety checks and
evidence digests. Candidate dominance requires no slower world, no greater
sweep count in any world and at least one improvement. Otherwise report the
trade-off or safety failure. The sweep count is an activity proxy, not CPU cost.

Example: compare 8-second baseline versus 2-second candidate. Across these
fixed worlds, the worst detection delay changes from 7 to 1 seconds, with 9
faster and 0 slower worlds, while the average sweep count increases by 13/6.
The comparison is a trade-off, not a recommendation to alter the live watchdog.
The modeled worker does not independently poll until watchdog detection,
whereas real worker claims can also trigger expiry recovery.

## Evidence overhead benchmark

Run from repository root:

    PYTHONPATH=. python scripts/evidence_benchmark.py --sizes 8 32 128 --rounds 3

This uses independent temporary real-kernel fixtures, alternates control and
capture order, and checks that first selected task and fence do not change.
The control disables only decision capture using a process-local mock. It is
not a runtime switch or a production bypass. Output contains raw timings,
median ratios and ledger event deltas. Local timing varies with machine load,
SQLite cache and storage; it does not establish production throughput or P99.
CI does not use timing as a pass/fail threshold.

## Validation and boundaries

Run python -m unittest discover -s tests -v, python -m file_system demo, and
python -m compileall -q file_system. Tests exercise historical immutable
recovery, censoring, distinct-task coverage, containment, tenant scope,
overlapping/transitive maintenance, separate approval, expiry without a new
seal, exact profile comparison and paired real-kernel recovery checks.

The new portfolio table is included in the existing projection journal. No
data migration requiring rewriting sealed events is introduced. These are
local reference components; production load, cross-host availability, real
causal experiments and unified PostgreSQL kernel storage remain open.

### Local benchmark observation

The first three-round run measured median capture-enabled claims of 2.88,
5.47, and 10.75 ms at queue sizes 8, 32, and 128. A transaction-local cache was
then implemented for committed plan parsing and digest verification in the
claim-time snapshot and RSI ordering scan. Every materialized task still
receives its own exact payload validation. The follow-up three-round run
measured 2.72, 3.66, and 5.44 ms, respectively; no first claim or fence changed.
The corresponding control medians were 2.63, 2.10, and 2.77 ms. At 128 tasks,
diagnostic capture still has nearly twice the control median, so further
scalability work is warranted. These are sequential small local experiments,
not a production latency guarantee or statistically significant comparison.
