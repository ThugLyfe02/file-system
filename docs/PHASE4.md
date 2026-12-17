# Phase 4 — governed agents, evidence learning and federation

This increment operationalizes the document's agent definitions, five-crew coordination,
VIBE evaluation, strategic intake, shared memory, and scoped execution. It extends the
existing kernel rather than introducing a competing data plane. All new persistent
control tables participate in the sealed transactional projection journal.

## 1. Immutable agent definitions and independent activation

Administrators propose a versioned JSON definition, reviewers activate the exact digest.
A new proposal immediately suspends the prior scope until activation. A manifest is
an intersection with the authenticated role, crew, namespace policy and trusted service
registry, never a replacement for them. Prefixes match whole logical path segments.

Example definition:

```json
{
  "apiVersion": "filesys/v1",
  "kind": "Agent",
  "subject": "researcher",
  "crew": "analyze",
  "spec": {
    "read_prefixes": ["/company/analyze", "/company/shared"],
    "write_prefixes": ["/company/analyze"],
    "services": ["checksum"],
    "providers": ["local-extractive"],
    "claim_tasks": true
  }
}
```

POST /v1/agents/propose with manifest and expected_version (0 for first revision).
POST /v1/agents/activate with subject, version, manifest_hash as a different reviewer.
POST /v1/agents/get with subject to inspect the manifest. Once definitions have
been provisioned, an administrator can POST /v1/agents/enforce with reason.
This is a one-way tenant transition: existing trust assessments are reset and
unregistered agents cannot access governed operations. Legacy tenants may still use
manual assessment and unregistered agents for compatibility. Strict mode is not
automatically enabled in existing databases.

## 2. Evidence-driven VIBE and strategic value

The intake endpoint (/v1/performance/intake) accepts strategic_value, relevance,
impact, effort and friction in 1..5, confidence in 0..100 and governance_pass.
It computes:

VSI = (strategic_value + relevance + impact) / 15 × confidence / 100
      × (6 - effort) / 5 × (6 - friction) / 5 × 100.

A failed governance gate gives zero and marks the item ineligible. This is relative
prioritization for intake, not an execution permission or a billing calculation.

After a terminal task, an independent reviewer submits quality, governance,
collaboration (0–100), target_seconds (1–86400), severity and evidence to
/v1/performance/review with task_id. Reliability comes from the terminal outcome;
efficiency comes from claim/finish event timestamps against the target. A rejected
or failed task contributes zero reliability and efficiency. The evidence captures the
claim and finish event digests and result digest. Duplicate task/fence reviews fail.

POST /v1/performance/refresh with subject derives the five-dimensional weighted
score, using the existing trust bands. At least three reviewed terminal tasks are
required, and every terminal task in the rolling 30-day window must be reviewed.
Strict-mode dispatch also checks current review coverage, not just a previously
cached trust score. POST /v1/performance/rollup returns member, crew and tenant results;
unqualified members contribute zero. Rollups use equal agent weight until a
separately validated business weighting model is introduced.

Critical findings, governance below 70, three recent minor/critical findings in
24 hours, or a qualified score below 60 trigger persistent holds. Independent
operators may set holds at /v1/agents/hold and a separate administrator can
release using /v1/agents/release (subject, reason). Release resets trust and does
not erase historical findings. Critical evidence still inside the assessment window
may prevent requalification. Holds apply independently of the numeric score.

These are human-reviewed performance measurements, not proof of factual truth.
Target choices and quality ratings require calibration. No live billing, compensation
or autonomous policy changes are made.

## 3. Evidence-preserving learning and freshness

An agent proposes a consolidation using /v1/consolidation/propose:
proposal_id, target, expected_version, title, excerpts. Excerpts are bounded exact
quotes with path, version and digest from current trusted memory. Sources must be
its own crew or the shared company namespace. Its own-crew destination requires
write scope under /company/{crew}/consolidated; a shared destination under
/company/shared/consolidated requires explicit reviewer approval.

A reviewer inspects /v1/consolidation/get and approves or rejects via
/v1/consolidation/review (proposal_id, spec_hash, approve, reason).
Approval checks every reference again in the same transaction as publishing a new
version. The shortest source TTL propagates. The published object records the
proposal and literal evidence, not generated paraphrases or invented conclusions.
Existing source records are not destructively rewritten.

Lineage freshness traverses current approved source versions and checks digest,
quote, expiry, depth and cycle bounds. A stale derivative abstains on reads and
retrieval. Approved plan evidence is revalidated at claim, and inference evidence
is checked at reservation and result publication. /v1/memory/freshness exposes
authorized stale paths and revisions for remediation. This is conservative:
a harmless source revision still requires re-review.

Explicit review of a shared consolidation is a declassification operation: reviewers
must verify the quoted content is suitable for all crews. Internal lineage checks
do not return source contents beyond the specifically approved excerpts.

## 4. Offline federation

Federation is an explicit Python API (file_system.federation.Federation), requiring
the optional crypto extra. An administrator exports a bounded set of current
directly shared trusted records to a named destination for a named purpose and a
short TTL. Ed25519 signs canonical bundle content under a distinct protocol domain.
No crew-private, personal, customer, consolidated or recursively federated records
can be exported through this path.

Import uses an independently configured pinned sender public key, verifies the
recipient, signature, identity, bundle lifetime and every record, and atomically
inserts destination-tenant quarantined copies. A repeated bundle is rejected; expiry
cannot be extended at import. The destination must still independently review the
new memory before it becomes retrievable. The caller is responsible for encrypted
transport and secure signing-key custody: signatures establish authenticity and
integrity, not confidentiality. There is no automatic network federation or peer
discovery.

## 5. Exact-action capability tickets

For local experimentation, generate a high-entropy key outside Git, chmod 600,
and use the existing serve command with --capability-key /private/key.bin.
This enables /v1/capabilities/issue and /v1/capabilities/revoke. An independent
reviewer issues a signed short-lived capability for an active worker lease,
bound to the authenticated tenant, subject, crew, service, call_id, task_id,
fence and exact canonical request digest. The maximum lifetime is 300 seconds
and the capability cannot outlive its task lease. Tokens are bearer secrets:
do not log or persist their plaintext in client traces.

The built-in checksum-governed service requires both independent approval and a
capability, as well as a live task and budget. Grant consumption, approval
consumption, budget debit and call reservation occur atomically; any refusal
rolls them all back. A held worker or invalidated lease cannot publish dispatch
results: the reservation becomes indeterminate and requires reconciliation.
Completed identical calls may return an idempotent stored response without a
second execution, subject to current manifest scope. No external side effect is
implied by a ticket or its issuance.

## 6. Validation and rollout

Run python -m unittest discover -s tests -v. Phase 4 tests exercise independent
activation, segment boundaries, strict migration, review coverage, performance
holds, stale provenance, exact quote verification, capability binding/expiry/
revocation/rollback, post-dispatch holds, signed recipient-bound federation and
replay. The earlier suites continue to exercise tenant isolation, audit replay,
queue fencing, backups, model protocol and the native console.

Suggested production sequence: stage manifests, run negative authorization
tests, rehearse strict migration on restored data, pin keys in a managed secret
store, calibrate acceptance data, and only then enable strict tenant policy.
The reference runtime remains SQLite; the previous PostgreSQL queue is a separate
proof. Production federation transport, rotation/key IDs, distributed transactions,
identity provider and external service qualification remain explicit gates.
