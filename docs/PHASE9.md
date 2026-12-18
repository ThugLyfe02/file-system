# Phase 9 — evidence-directed recursive improvement

This increment builds on the bounded scheduler adaptation, independently
qualified challenge suites, durable local receipts, predictive observatory,
incident memory and witnessed recovery. It develops the research process
itself, not an unrestricted self-modifying service.

## 1. Prospective champion/challenger observatory

A study is registered for a crew with a fixed number of forecast cohorts,
minimum sample count, fixed model family, fixed evaluation gate and deadline.
A different reviewer approves enrollment before any prospective predictions
are captured. The existing forecast transaction automatically attaches the
first eligible cohorts in that crew after approval; no caller can choose to
exclude an unfavorable enrolled outcome.

The fixed challenger family is:

- incumbent: existing exact-stratum shrinkage model with 8 pseudo-samples;
- global: the beta-smoothed historical miss frequency;
- shrink-2: more responsive exact-stratum shrinkage;
- shrink-32: more conservative exact-stratum shrinkage;
- lease-hierarchy: partial pooling through the lease-band parent, then the
  finer exact feature stratum.

All models receive the same earlier settled training data and exact future
cohort membership. Predictions are integer parts per million; they live in
the sealed forecast specification. Settlement uses the original fence and
300-second outcome definition. A distinct evaluator closes only after all
enrolled cohorts reach a terminal state. An invalidated cohort or incomplete
expired enrollment prevents qualification. Rejected or qualified studies
cannot be evaluated a second time.

The preregistered qualification rule requires the minimum total sample size,
all enrolled cohorts settled, at least three cohorts, at least two cohort wins,
at least 2% lower pooled Brier error than the incumbent and no cohort loss.
The deterministic tie-breaker is total squared error, then model name.

Scores are comparative on these observed cohorts. They are not a p-value or
statistically independent sampling: workloads and feature strata can be
correlated, operators control capture timing, and choosing among challengers
introduces selection effects. A recommendation is research evidence only,
not model deployment. The existing forecast predictor remains unchanged.

## 2. Actual-kernel recovery fitness laboratory

The registered drill suite has five fixed synthetic recovery cases and two to
eight deterministic timing variants. The independent evaluator executes each
in a separate temporary local kernel, with a synthetic tenant, data and
private target receipt database. No production credentials, caller-supplied
scripts, network destinations, or production stores are accepted.

| Case | Invariants exercised |
|---|---|
| Expired unbound lease | Requeue, monotonic fence, stale completion rejection, independently verified recovered outcome |
| Failed dependency | Parent preserved, child and grandchild blocked, no eligible downstream replay |
| Stale plan evidence | Completion rejected, task contained, no rerun |
| Positive target commit gap | Task blocked, authenticated receipt recovered as confirmed-stale, one budget debit |
| Negative target commit gap | Independent seal and immutable tombstone, stale task rejected, one budget debit |

Each case checks the actual ledger and all operational projections. Any failed
assertion or exception produces a rejected result. The target commit-gap
fixture pauses the dispatcher after durable admission: it does not kill a
process, a separate earlier integration test covers process death. Timing
variants are distinct lease lengths, not independent samples of production
failure distributions.

The drill report is immutable, independently reviewed, and can optionally be
pinned into a new scheduler RSI rollout with `drill_id`. Its release authority
must be independent of drill registration and evaluation; the registered
evidence expires after seven days. Existing RSI qualification and canary
guardrails still apply. No drill changes live production state beyond its
own registration and evidence record. It is not a real external failover.

## 3. Recovery genome

A genome qualifies only one deliberately conservative family: a local task
lease expired with no bound dispatch evidence. A tenant/crew/attempt-band
signature is used, with no cross-tenant history and no user-provided
executable playbook.

At least three distinct tasks must have independently verified recovery
events. All matching incidents in the bounded history must have verified
recovery, not just closure. Repeated incidents for one resource do not inflate
distinct task support. The original sealed recovery after-image is checked
against the recovery event's proof digest, including the original task and
fence, even after a later incident closure overwrote its live resolution.

A separately qualified recovery drill is pinned alongside the historical
record. A new independent review must find the evidence unchanged. A status
read recomputes evidence and freshness and abstains if anything changed,
including a newly unverified matching incident or expiry. The result is a
versioned, non-executable recommendation to inspect existing watchdog
conditions and independently verify the recovered outcome. It does not
automatically retry, release holds, grant scope, or resolve ambiguous effects.

The strict signature and complete-evidence gate trade recall for
auditability. Historical analogues do not prove root cause, future outcome,
or complete absence of unrecorded dispatches.

## 4. Temporal knowledge intelligence

The temporal-diff endpoint compares two exact sealed projection cursors,
using the corresponding event timestamps as historical observation times.
It verifies the full ledger and each replayed before-image; clock regression
inside the interval causes abstention. The source is never altered.

For requested authorized paths, it reconstructs the latest revision at
each cursor and assesses the then-current trust, expiration, and recursive
consolidation provenance. It traverses the union of both visible descendant
graphs, detects content changes separately from revision-only or
freshness changes, and identifies active plan tasks at the later cursor
whose pinned evidence became invalid.

The result carries only path and proof metadata, not raw knowledge bodies
or excerpt text. Current ACLs govern visibility; hidden descendant paths
are not returned. Depth, node, task and complete-graph bounds fail closed;
the report discloses truncation of displayed findings. A historical record
is not an authorization to read old private state or a claim that present
knowledge is true. Dependency reach is not causal business impact.

## 5. Evidence-directed research portfolio

The research portfolio generates a bounded candidate set from actual
observed evidence deficits rather than accepting arbitrary claimed utility:

- insufficient supported forecast outcomes;
- unreviewed terminal task outcomes;
- open or contained incidents;
- missing or rejected forecast shadow studies with enough supported data;
- endorsed scheduler experiments missing multi-scenario challenge evidence.

Scores are explicit ordinal proxies for reliability, governance and
adaptation coverage. Operators provide all estimated research costs,
budget units and optional crew caps. The existing exact bounded allocation
solver maximizes worst-axis utility, then total utility, then minimizes cost.
Zero budget and an empty allocation are valid abstention cases. The score
is not a dollar estimate, calibrated information gain, or expected ROI.

An independent reviewer re-computes the same evidence set and exact
allocation before endorsement. Stale or expired proposals must be replaced,
not silently revised. Endorsement allocates nothing in production: no
budget debit, task submission, model call or automatic research dispatch.
This is strategic planning evidence, not an execution treasury.

## 6. Validation and deployment boundaries

The journal includes new study, membership, drill, genome and research
portfolio projection tables; the witnessed reconstruction path preserves
new state and its constraints. Console panels display their actual
lifecycle counts and clear them on disconnect. Tests cover prospective
enrollment, expiry, insufficient or invalid evidence, independent reviewer
roles, exact report bindings, recovery proof after closure, real kernel
drills, historical derivation invalidation, missing cost estimates and
changes in portfolio evidence.

Remaining work includes randomized production workload-level experiments,
independent multi-host target and witness deployment, statistical
forecasting on genuine production traffic, full PostgreSQL kernel migration
and externally reviewed operational cutover. There is no automatic
code-writing, policy-rewriting or authority-expanding improvement loop.
