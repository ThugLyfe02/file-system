# Phase 7 — irreversible-effect discipline and adversarial improvement

## Why this increment exists

A scheduler that can learn how to order work is not sufficient if its actions
can be duplicated by a crash, if its proposed improvement survives only one
hand-picked workload, or if materialized state cannot be recovered without
trusting damaged tables. This phase adds three independently testable control
planes, not an unrestricted agent that rewrites its own safety policy.

## 1. Durable effect intention and independent target receipts

The reference target is a **separate SQLite file**, not a third-party
integration. Its only effect is one immutable authenticated digest receipt.
No arbitrary URL, subprocess, email, payment, credential or external tool is
accepted. This is an executable protocol foundation for future integrations.

The worker must hold a current task fence, explicit active manifest with the
effect-local service, level-three trust and a fresh assessment. Strict tenants
also need current reviewed performance evidence. The worker requests an exact
approval with this canonical payload:

    {"effect_id":"effect-1","task_id":"task-1","fence":1,
     "sink":"target","payload":{"operation":"record","value":7}}

The approval is independently reviewed; the enqueue transaction consumes it,
debits one budget unit, pins the manifest version and digest, and records the
effect. A replacement manifest, even one containing identical permissions,
invalidates the original authorization. Expiration is the minimum of task
lease, approval expiry and requested intent lifetime.

| Kernel state | Meaning | Next step |
|---|---|---|
| queued | Approved intent committed; no dispatch owner | Independent dispatcher or containment |
| dispatching | Dispatch fence and lease committed | Verify target response; never re-dispatch |
| ambiguous | Outcome uncertain or authority lost before dispatch | Independent reviewer reconciles |
| confirmed | Authenticated applied receipt; current authority at confirmation | Task may finish |
| confirmed_stale | Applied receipt exists but authority is no longer current | Investigate; not a successful task |
| sealed | Target has immutable no-apply tombstone | Investigate; not a successful task |

The target serializes apply and seal on the same tenant and effect identifier.
It commits exactly one disposition for that identifier under its own
transaction. On repeated calls the hash must match; otherwise the operation is
rejected. A response carries HMAC over version, target id/key fingerprint,
tenant, id, canonical request hash, disposition and timestamp. The kernel
rejects a mismatched receipt, and an applied receipt must predate the
dispatch authorization deadline. The target's clock is trusted host time.

### Crash windows

| Fault | Persisted evidence | Recovery |
|---|---|---|
| Failure before intent transaction commits | No intent, no debit, no consumption | Normal caller retry |
| Intent commits and dispatcher never starts | Queued, then ambiguous on expiry | Seal target |
| Dispatcher commits claim but dies before target commit | Dispatching | After lease, seal target |
| Target commits then dispatcher dies | Positive receipt in target DB | Independent reconciliation |
| Target commit races independent seal | One target transaction wins | Return same terminal receipt |
| Manifest/task authority revoked while action in flight | Possible positive receipt | Preserve as confirmed-stale |
| Watchdog sees expired task with bound intent | Task fenced and blocked | No automatic task replay |

No absence lookup is treated as proof that an effect cannot happen later.
Only the target's atomic seal provides that proof. An ambiguous intent is
never sent again. This is intentionally conservative: it trades availability
for safe reconciliation. Budget is not refunded by these paths.

Use the existing separately authenticated admin/orchestrator and reviewer
identities. The reconciler must differ from the original worker and
dispatcher. The target key is an operator secret and is not exposed through
HTTP. A shared HMAC key authenticates receipts against accidental corruption
and untrusted callers, not against the trusted host or malicious key holder.

The protocol does not claim distributed exactly-once effects for generic
vendors. A vendor integration must supply an atomic idempotent terminal
operation, authenticated receipt, a durable negative tombstone or an
equivalent fencing contract, and independent qualification. A vendor without
these semantics must remain manual/indeterminate. Deleting or rolling back
the target receipt database invalidates the assumptions.

## 2. Independent qualification gauntlet for scheduler RSI

Existing endorsed single-scenario experiments can now be subjected to a
precommitted, independent suite. Strict manifest-enforced tenants must use this
gate before starting a new rollout. Legacy tenants can opt in per rollout.
Existing live rollouts retain their already committed specification.

1. The experiment retains its original development and holdout runs.
2. An independent curator registers six to eighteen scenarios covering all
   six stress families: budget, deadline, dependency, correlated shock,
   capacity, and failure. Each case must actually exercise its named family.
3. Structural duplicates (including renamed jobs) and the original
   development scenario are rejected. A deterministic scenario fingerprint
   excludes cosmetic job ids and normalizes dependency references.
4. A different evaluator uses a fresh seed, with domain-separated per-case
   seeds, recomputes all results, and commits the entire evidence report.
5. Any case with a mean, downside, cost, failure or deadline regression blocks
   the entire suite. At least two thirds of cases must improve; ties cannot
   manufacture success.
6. One suite per experiment and one terminal evaluation prevent repeated
   resampling after a failed result. The release authority must differ from
   the suite curator/evaluator and original experiment author/reviewer.
7. The release pins both suite and report digests, the experiment and
   simulator version and the seven-day maximum age.

This remains a synthetic challenge suite. It does not provide a statistically
valid real-world treatment effect, nor does it certify an arbitrary new
algorithm. Cases may still be correlated or selected favorably by trusted
operators. Existing factual baseline, real task canary, independent reviews,
rollback rules, rollout limits and generation predecessor checks remain
necessary. The approved production candidate is still FIFO-to-density only.

## 3. Witnessed reconstruction

The operator can use the offline Python API to produce a fresh, tenant-only
database from an authenticated exact-head HMAC checkpoint and the original
sealed before/after journal. It ignores damaged materialized projections,
verifies every ledger link, replays every journal change, validates foreign
keys and the reconstructed kernel, checkpoints the WAL and atomically
publishes without overwriting an existing destination. The source is opened
read-only. Pending unsealed journal changes cause rejection, not guesswork.

    from file_system.restore import rebuild
    report = rebuild(source, destination, admin,
                     checkpoint=externally_pinned_checkpoint, key=witness_key)

The destination is a **quarantine copy** by operational designation, not an
automatically activated failover. It is a valid SQLite database; the operator
must not configure it as a live service until all old workers are fenced,
target receipt stores independently verified, unresolved effects reconciled,
and the identity/key configuration restored. The witness must be held off the
source host and represent the latest expected head, not a conveniently old
backup. The target database and external vault keys are not reconstructed by
this API. Rebuild only after a controlled incident and while preventing
concurrent source cutover; the source may advance after its read snapshot.
SQLite metadata cannot prove which source is authoritative after a split.

## 4. Finite interleaving reference model

The model explores all reachable combinations of queued, dispatched,
ambiguous and terminal kernel dispositions; absent/applied/sealed target
state; expired lease; and revoked authority. It checks that terminal states
cannot change, negative receipts never coexist with an applied effect,
positive receipts require a committed effect, and no second commit exists.

    python -c 'from file_system.invariant_lab import verify_model; print(verify_model())'

This is a bounded reference model, not formal verification of the actual
implementation. Actual tests separately kill a subprocess after the target
commits but before the kernel records its receipt; race target apply and seal,
race two dispatchers, invalidate manifest revisions, test watchdog fencing,
and reconstruct state from deliberately damaged projections.

## 5. Operating boundaries and next steps

- The SQLite kernel and local target are distinct commit domains but not a
  multi-host high-availability system. Shared-host failures are not covered.
- A trusted process with direct DB/key access is outside the threat boundary.
- Clock rollback, receipt-store rollback, and host compromise require
  operational containment and independent incident response.
- The PostgreSQL DAG queue from earlier phases remains a separately tested
  substrate, not a migrated copy of this kernel or target.
- Next meaningful extensions: independent asymmetric receipts, target
  replication with monotonic fencing, expiry under a trusted time source,
  production shadow traffic and outcome-stratified evaluation, and audited
  cutover with a persistent external witness quorum.
