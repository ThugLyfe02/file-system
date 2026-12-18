# Phase 10 — Institutional learning with reproducible evidence

This phase extends the governed agent filesystem with five connected reference
implementations. It builds on the existing independently reviewed plan metadata,
event ledger, sealed projections, supervised RSI epochs, recovery experiments,
forecasting and research portfolio. It does not introduce a new execution
authority or replace the scheduler's bounded release controls.

## 1. Evolutionary lineage

A lineage is a per-tenant, per-crew sequence of generation links. Each link
contains the specification hash, previous link hash and terminal evidence hash.
A live generation has no terminal hash; its link becomes final only on
termination. Historical completed links are derived from the original sealed
projection, not the mutable current task views.

Terminal evidence is reconstructed from the projection commit sealing the
transaction containing the single rollback or completion event. The report
includes stage exposure counts, matching-fence terminal states, review evidence
digests, coverage and observed quality, governance, reliability and efficiency
deltas relative to the originally pinned baseline. It distinguishes a completed
epoch from a demonstrated improvement. Later reviews cannot rewrite the
terminal transaction evidence.

Protocol:

1. An orchestrator or admin proposes one retrospective per terminal generation.
2. A separate admin/reviewer accepts or rejects the exact specification digest.
   The original release author and promoter cannot conduct this review.
3. An admin distinct from the retrospective proposer/reviewer may optionally
   attach the accepted review to the immediate successor RSI start.
4. The reviewed evidence expires after seven days. At least three distinct
   independently reviewed baseline attempts must both start and be reviewed
   after the original terminal cursor; previously used samples do not qualify.
5. The existing RSI experiment endorsement, fresh baseline, bounded canary,
   separate promotion and rollback guards still apply.

The new gate is opt-in through lineage_review_id for compatibility with earlier
callers. No existing policy is changed automatically. Terminal report reconstruction
verifies the ledger and projection; external witnesses are still necessary to
detect an adversary capable of replacing the whole local ledger.

## 2. Claim-time opportunity accounting

A first-attempt committed plan task now records a versioned, digest-bound
decision snapshot in the same lease transaction immediately before task.claim.
The snapshot captures comparable approved alternatives in the crew:
- queued, first attempt, committed plan and exact approved task payload;
- complete dependencies;
- fresh, authorized, agent-manifest-scoped source evidence at the time checked;
- declared value, units, risk class and full reviewed step digest.

Non-plan tasks and retries have no comparable approved score and are not
included. If the total queued population exceeds 128, the diagnostic abstains
without changing the scheduler decision. A selected task that cannot be
reconfirmed during capture likewise produces abstention.

The read-only analysis verifies event adjacency, actor, selected task, fence and
snapshot digest. It compares approved declared value and exact rational density
against the best observed available alternative and lexical FIFO choice. Factual
finish/exhaustion and independent review evidence are shown separately.
The cohort endpoint reports bounded recent snapshots, explicit abstention and
review counts, and whether earlier history exists. The result is *not*
counterfactual outcome estimation or proof that a different action would have
produced a better result. Actual downstream task utility is not interchangeable
with declared priority.

## 3. Revision survival

Memory survival measures how long an exact trusted revision remains the latest
revision before supersession or expiry of its own TTL. Every included revision
must correspond to an authenticated ledger event, with matching version, state,
digest and nondecreasing timestamps. Analyses are pinned to an existing sealed
cursor, including the cutoff clock.

The estimator uses the empirical Kaplan–Meier product limit with failure events
processed before censoring at tied durations. Right-censored current revisions
remain in the risk set until the cutoff. Median tenure is reported only when
the observed survival curve first reaches one half. An inspect request must
explicitly specify authorized paths. Complete analysis bounds are 64 paths,
512 revisions per path and 4,096 pooled episodes; exceeding a bound is an
explicit conflict rather than silent sampling.

Review-due is advisory: five or more observed losses, an estimable median and
a currently surviving revision at least as old as the median. This signal does
not expire, overwrite or auto-promote knowledge. Exact revision lifetime is
not semantic accuracy, source-dependency freshness or a calibrated probability
of truth; correlated episodes are not independent observations. Existing
temporal provenance analysis handles separate dependency invalidation.

## 4. Prospective architecture fitness

A study pre-registers a crew, hypothesis, 60–86,400-second duration and
minimum 3–128 claims per cohort. Registration seals the preceding equal-length
baseline window and its exact attempt evidence. The candidate window is
fixed prospectively, not selected after viewing outcomes.

Windows are half-open intervals, including their start and excluding their end.
Candidate claims must also follow the registered baseline cursor. Every claim
in the window is included at its exact fence, including retries; terminal
failure/exhaustion is counted, and incomplete or unreviewed attempts remain in
the denominator. Late finishes and reviews outside the observation window do
not repair the historic cohort. The report records individual attempt
digests, factual success, review coverage, metric sums and governance incidents.

Separate evaluation is allowed only after the horizon. It reconstructs and
verifies the original baseline, rejects regressing ledger clocks, and compares
exact rational means, including success. Missing coverage, small cohorts or
governance incidents veto eligibility; any metric regression is flagged.
There is no arbitrary scalar weighting to hide regressions. Positive evidence
with no regressions is labeled observed improvement, a tie observed
noninferiority, and incomplete evidence inconclusive.

Bounds: 8,192 events and 512 claims per window. The study is observational:
workload mix, review practices and personnel may differ. Exact noninferiority
of observed means is not statistical noninferiority, production certification
or a causal effect. Studies cannot promote an RSI candidate or change code.

## 5. Research diagnostics

The evidence map integrates recent sealed RSI outcomes, independent
retrospectives and the latest registered fitness study. It abstains on trends
without three or more consecutive complete generations with enough reviewed
promoted-stage outcomes. It reports repeated nonpositive observed deltas,
mixed deltas or nonnegative deltas only for comparable covered generations.
It surfaces rollback follow-up, missing reviews, missing retrospective and
fitness gaps as operator-facing research opportunities. It makes no claims
about future performance or the expected return of additional investment.

## Verification and operational boundaries

- Run the full unittest suite with python -m unittest discover -s tests -v.
- Run the demo and compile the Python package.
- Phase-specific tests cover immutable terminal evidence, independent review,
  successor fresh-baseline admission, decision snapshot exactness, stale
  evidence exclusion, queue-bound abstention, tenant isolation, survival ties,
  expiry, sealed historical reproduction, and fitness missing/late reviews,
  horizon, independence, exact rational arithmetic and clock regression.
- New tables use the existing projection-journal infrastructure, so old sealed
  data remains readable and new writes remain recoverable.
- This is a bounded local reference implementation. Additional ledger scans
  and queue evidence checks have not been benchmarked under production load.
- No externally deployed action adapters, automatic model changes, causal
  inference, multi-host availability or unified PostgreSQL storage are implied.
