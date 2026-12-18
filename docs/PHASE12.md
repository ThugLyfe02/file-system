# Phase 12 — Institutional intelligence accounting and reproducible evidence

Phase 12 integrates five existing foundations: sealed projection history,
independently reviewed task performance, exact approved plan pins, prospective
fitness cohorts, and immutable terminal RSI generation evidence. It introduces
analytical tools, not new operational permissions.

## Intelligence debt

At an authenticated sealed cursor, inventory gaps across the tenant's visible
memory, tasks, incident desk, effects, rollout retrospectives, forecasts and
fitness studies. Current historical clock means the event time of the selected
seal, not the wall time of the HTTP request. The caller can record another
normal state-changing transaction before obtaining a newer sealed inventory.

The inventory preserves distinct identities for missing task reviews (task and
fence), expired leases (task and fence), stale evidence pins (task, fence and
path), missing accepted retrospectives (rollout), unresolved incidents,
effect outcomes requiring attention, and overdue evaluations. Tenant-wide
knowledge debt includes only authorized paths. Crew-filtered results do not
assign shared or personal knowledge to a particular crew. Effects with
confirmed stale target receipts are identified separately from ambiguous
effects. No unsafe retry is proposed.

Priority is an ordinal investigation category: containment, review or research.
No invented scalar blends urgent containment with less urgent analysis. Reports
provide population counts, full inventory digest, explicitly bounded returned
items and truncation markers. The complete-analysis bound is 12,000 relevant
projection rows and 8,192 debt entries. It is not a scalable analytics store.

Two sealed inventories can be reconciled by stable identities into new,
no-longer-observed, retained and changed evidence sets. A no-longer-observed
item is not necessarily resolved: a stale plan can leave the active
population without becoming usable. Clock regression within the comparison
range vetoes the measurement.

Budget triage accepts an explicit integer effort estimate for each observed
debt category and a bounded total budget. It maximizes the number of
investigations at successive priority tiers and leaves the most remaining
budget by ordering equal-tier items by effort, then stable identity. Lower
tiers may use leftover effort even if a higher-tier item cannot fit. This is
exact for equal ordinal value, independent indivisible items and no
prerequisites. It is not an estimate of business value, nor an overlap-aware
knowledge repair plan; multiple debt entries may relate to one task.
No budget is reserved, no task or effect is touched, and no action is executed.

## Learning yield

An evaluated prospective architecture fitness study pins the candidate claim
cohort, denominator and observation horizon. This new analysis reconstructs
the exact candidate window and scans authenticated historical claim, finish,
exhaustion and performance-review events in event sequence order.

For each candidate claim, independently qualifying support is a previous
different logical task from the same crew with the same exact trusted
revision pin, a successful terminal outcome, quality at least 70, governance
at least 80, no severity and a valid independent review recorded strictly
before the claim. The review must bind the original claim and finish digests.
Later reviews cannot retroactively affect membership. The same logical task's
retry is not independent cross-task support. Updated revision digests do not
inherit support from the older revision. Source bodies and path names are
not returned, and current read authorization governs whether a pin can
participate.

Every candidate claim is classified into reused (all pins supported),
first_use (no qualifying previous use; not necessarily literally the first
access), partial_reuse, no_pins or unsupported. For the two comparable
groups, use the existing exact planned-workload profiles and complete review
criteria. Report standardized reused-minus-first-use differences only on
common support, preserving classes excluded from the contrast and explicit
whole-window coverage. At most 8,192 claim/finish/review events and 32,768
distinct pin/task support entries are considered; exceedance is a conflict.

The comparison does not demonstrate information transfer or causal uplift.
Selection, task difficulty, reviewer differences and other unmeasured
variables remain. No training, provider call or deployment occurs.

## Cross-generation persistence

Select the latest three to eight consecutive RSI generations (including any
nonterminal or rolled-back candidates). A terminal cohort comes from the
original seal recording its completion or rollback. Match promoted exposures
and independently reviewed baseline samples on exact approved workload
profiles. Each profile must provide at least two qualifying reviewed
observations on both sides of every selected generation, with no severity or
governance below 80 in those observations.

The estimator uses a single common-support set and pooled profile weights
across all generations, preserving per-generation baseline and promoted
denominators. Each generation's mean delta relative to its own baseline uses
exact rational arithmetic. A positive nonregressing pattern requires three or
more fully supported completed consecutive generations with positive observed
deltas and no metric regression. A live, rolled-back or incompletely
supported generation precludes a complete persistence claim.

Interpret the result as repeated observed relative differences only. Baseline
cohorts can overlap, dependencies can correlate workloads, and neither
statistical independence nor real causal performance is established.
Never multiply these relative differences into a claimed compound return.

## Historical workload replay

The same evaluated fitness cohort can be replayed as a bounded model using
actual recorded terminal outcomes and claim-to-finish duration rounded up to
whole seconds. Only complete first-attempt independently reviewed planned
workloads of up to 64 tasks are supported. Any unsupported/incomplete claim,
repeated attempt, or external dependency not demonstrated complete before the
window causes whole-cohort abstention rather than silent dropping.

Topologically order tasks with recorded claim order as the tie breaker.
Allow only FIFO and declared value density policies, neither of which consumes
recorded future outcomes as a priority input. Both receive identical fixed
durations and terminal outcomes, supplied hypothetical capacity and budget,
and no invented deadlines. Record scenario digest, model deltas, and the
trace from each replay. All tasks are modeled as available initially subject
to dependency completion. Actual release times, policy-dependent outcomes and
workload interference are not modeled. This is deterministic sensitivity
analysis, not real scheduling or causal identification.

## Exact local evidence archive

The journal repeats before and after SQL JSON strings. A local archive codec
interns exact strings into a dictionary and compresses the canonical envelope
with zlib. The encoded format carries the tenant and exact sealed head.
The archive is sensitive plaintext-after-decompression, not encrypted.
It must stay inside an authorized local trust boundary; the HTTP endpoint
returns size and digest measurements only, never archive bytes.

The codec validates canonical shape, event sequence, dictionary references,
unique and used entries, journal order, supported table names, exact external
tenant/head, compressed and decompressed sizes and the cumulative dictionary
expansion size. Bounded limits are 16 MiB for encoded raw and compressed
content, 16,384 events and 32,768 journal rows. An inert in-memory SQLite
database contains only log tables; reconstruct its state using the existing
sealed projection replay and compare its digest with the source. There are no
live worker objects, external adapters or operational kernel in verification.

The local caller must retain an independently authenticated expected head
(e.g. the existing witness mechanism); a hash stored solely inside an archive
does not authenticate it independently. This is an archive codec, not a
physical compactor, backup transport, live restore mechanism or replacement
for encryption and access control. No live data is deleted. Report original
JSON bytes, dictionary JSON bytes, compressed archive bytes and plain zlib
baseline so that compression claims are not inflated relative to the real
alternative.

## Validation and boundaries

Run python -m unittest discover -s tests -v, python -m file_system demo, and
python -m compileall -q file_system. Tests cover debt transitions, historical
scope, priority budgeting, prior-review membership, late review exclusion,
revision changes, tenant boundaries, archive tampering and expansion limits,
actual three-generation RSI completion, and whole-cohort replay abstention.
All new routes are read-only; all analysis uses preexisting sealed records.
Production scale, randomized evaluation, encrypted archive operations and
multi-host availability remain open.

## Recovery strategy tournament

The phase 11 real-kernel watchdog fixture now supports a finite tournament of
two to five distinct cadence settings, each evaluated on the same twelve
lease/phase worlds. Optional operator-supplied worst-delay and total-sweep
limits filter the synthetic outcomes. A cadence dominates another only when
no individual world has higher delay or more sweeps and at least one
world/metric improves. All eligible nondominated settings are returned,
rather than collapsing competing costs into an arbitrary winner. A safety
failure or exceeded resource limit is explicit, and an empty frontier
abstains. The maximum 60 isolated kernel executions are local synthetic
fixtures; no production watchdog setting is changed.

### Local archive size observation

A synthetic fixture with 20 trusted revision pairs and 21 budget writes
produced 142 events and 61 journal rows. Original JSON measured 305,247 bytes,
ordinary zlib measured 16,754 bytes, and the verified dictionary archive
measured 16,587 bytes. Relative to raw JSON, compression is substantial; the
incremental gain versus ordinary zlib in this fixture is about 1%. This
measurement does not imply substantial savings beyond compression or physical
database compaction. The significant property here is independent anchored
round-trip verification.

Reproduce the fixture using PYTHONPATH=. python scripts/archive_benchmark.py
--revisions 20 from the repository root. The archive bytes themselves are not
written or printed by this benchmark.
