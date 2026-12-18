# Phase 3: implementation and acceptance evidence

The third increment builds application-level features onto the transactional journal, rather than replacing the existing kernel. The new object, plan and model projections use the same transaction sealing and replay verification. Data remains local by default.

## Encrypted artifact vault

The vault encrypts binary data using AES-256-GCM, with a fresh random 96-bit nonce per newly stored object. Two domain-separated HMAC derivations from the tenant/key-version master key produce an encryption key and content identity key. The content identifier is an HMAC of bytes, preventing comparison across different tenant/key-version namespaces without the keys. The associated data binds the tenant, key version, content identifier and plaintext length. Deduplication authenticates existing ciphertext before reusing it.

Reference objects are versioned separately, with a logical path, source, media type and expiration. They start quarantined and require independent approval before ordinary reads. Every change is journaled. Read verifies authenticated encryption and keyed identity. Configured key versions allow old content to remain readable during key rotation. The system does not automatically re-encrypt or remove old versions. Keys are operator-supplied, not in the database or repository.

### Enable the vault

Install the crypto extra (cryptography). Generate high-entropy 32-byte master keys using a trusted secret manager or OS CSPRNG. Write an external private JSON file. The structure is:

```json
{"tenant-id":{"active":"v1","keys":{"v1":"BASE64_OF_32_RANDOM_BYTES"}}}
```

The placeholder is not valid key material. On POSIX the file must not be group/world readable. Start the existing loopback service:

```sh
python -m file_system serve --database local.db --identities /private/identities.json --artifact-keys /private/artifact-keys.json
```

No key configuration means artifact routes are not present. The maximum individual payload is 64 KiB, unique plaintext-byte quota defaults to 32 MiB per tenant, and references are bounded at 10,000 versions. Journal overhead, ciphertext expansion, metadata, backups and storage IO are additional. The proof is encrypted object storage inside SQLite, not S3/MinIO or complete database encryption. Existing memory and task bodies are not encrypted by this module. TTL hides data without physical erasure; retention and legal hold workflows are production requirements.

## Inference broker

The provider interface is a fixed trusted-process registry. Each provider has an ID, crew allowlist, unit cost and minimum trust. External provider descriptors are refused by default. The bundled provider is deterministic extractive selection, not a neural LLM.

The broker chooses current scoped evidence with the hybrid ranker, captures exact references, revalidates evidence inside admission, checks fresh trust, atomically debits the budget and reserves a unique run ID. The provider receives only question and selected excerpts with ephemeral citation IDs. No tool schema or credentials are passed. The output contract allows supported or abstain and a bounded list of exact quotations. Validation rejects invented quotes, unrecognized IDs, duplicate claims, and tool-call-like extra fields. The broker maps each quotation back to source, version, digest and character offsets and revalidates source revisions before publishing. Prior runs are replayed only if current evidence remains accessible and unchanged. Failed or uncertain operations retain their reservation rather than retrying automatically.

Exact quotation proves that the text appears in the source, not that the source is true or the quote answers the query. The broker does not authorize tools, arbitrate general reasoning, guarantee factual correctness or defend against a malicious trusted handler. Provider integration will need separate egress policies, secrets broker, attested execution, cancellation/timeouts and credential configuration.

## Reviewed workflow planner

Candidates explicitly specify crew, objective, positive units, value, risk category, topologically ordered dependencies and cited memory paths. A bounded deterministic dependency-closure density heuristic selects a feasible plan under the requested planning budget. It is not a global optimizer; it can omit tasks. Every delegated evidence path must be visible to the intended crew, and private/team/audit paths are non-delegable.

The proposed plan contains exact evidence versions, a content digest, selected tasks and omitted candidates. Independent reviewer approval is bound to the digest. Only the proposing operator may commit it, and the transaction rechecks all references and task identifiers before materializing the durable task graph. A collision rolls back the entire plan. Planning units are an estimate, not a debit; actual gateway and inference operations still enforce transactional resource budgets and separate action approvals. No task automatically invokes an external tool.

## PostgreSQL multi-session queue

The separate fs_queue migration provisions an operator-owned principal mapping keyed to the authenticated database session login. Workers cannot read/write the underlying tables and can invoke only the role-scoped stored functions. Manages enqueue/cancel; workers claim, renew and finish. Claims use row locking and SKIP LOCKED; leases derive from database time. Every successful claim increments a fence and attempt counter. Expired jobs can be reclaimed; exhausted jobs are marked failed. Stale or wrong-worker completions fail. Queue operations append operator-visible transition evidence within the same transaction.

CI exercises dedicated tenant identities, wrong-role and wrong-worker denial, cancellation, and two concurrent database sessions. This is a separate queue implementation, not a clustered deployment or direct replacement for the SQLite task tables. It does not yet integrate the core kernel DAG, journal/signature model, app budget transactions, provider calls, or cross-service side-effect fencing. The queue must be migrated, provisioned and integrated under a separately approved architecture. No external connector is enabled.

## Operations console

The loopback HTTP console is read-only. Static assets have a restrictive content security policy, no CDN scripts, no cross-origin requests and no browser-persisted token. A manually provided bearer token authorizes the current tenant summary. The console displays verified projection counts, current memory states, task and call states, trust distribution, action approvals, model runs, plan states and a snapshot digest. It displays no raw memory, artifact contents or signing secrets. Snapshot authorization is separate from basic operator status. Disconnect clears the token and displayed tenant data.

The optional browser smoke test uses ephemeral synthetic data, exercises actual authentication, snapshot, refresh/disconnect flows and desktop/mobile layout constraints. It is separate from the HTTP API regression test.

## Benchmark and quality gate

The synthetic benchmark includes 100 versioned, independently approved documents with deliberately similar project identifiers. The original hybrid candidate returned irrelevant near-matches, producing 20% precision at top-five despite 100% recall. The new exact-coverage evidence gate restricts ranking to exact matching records when such records exist; otherwise feature fallback has stricter thresholds. Regression tests assert candidate qualification on the exact-identifier fixture. Lexical-only retrieval no longer computes unused character vectors.

Use the benchmark script to reproduce measurements. Report only machine-specific results, not general semantic performance. Exact-coverage gating trades some exploratory recall for precision, and needs representative held-out evaluation on real enterprise queries before rollout. No neural embeddings or semantic provider credentials are bundled.

## APIs

| Endpoint | Body fields |
|---|---|
| /v1/artifacts/put | path, content_b64, source, expected_version, optional media_type and ttl_seconds |
| /v1/artifacts/read | path, optional version and review |
| /v1/artifacts/promote | path, expected_version, reason |
| /v1/artifacts/metrics | empty object |
| /v1/inference/providers | empty object |
| /v1/inference/invoke | run_id, question, optional provider, limit, max_chars |
| /v1/plans/propose | plan_id, steps, budget |
| /v1/plans/get | plan_id |
| /v1/plans/approve | plan_id, spec_hash |
| /v1/plans/commit | plan_id, spec_hash |

Every endpoint derives identity from the server's bearer credential mapping. No caller-supplied principal is accepted. Artifact keys exist only in trusted configuration; provider implementations exist only in process configuration.

## Release boundaries and upgrade behavior

Existing phase-2 journal history remains replayable because added projections start empty; historical snapshot aggregate hashes now include newly introduced empty projection categories, so compare snapshots under a stable schema version. A pre-phase-2 database still requires explicit baseline migration. The old ledger hashes and signed prefix evidence are not changed. No production database migration or live deployment was attempted.

The next production gates are actual PostgreSQL kernel parity and migration, scalable content/object storage, externally witnessed replicated state, real provider onboarding, hardened OS sandbox/identity isolation, true neural retrieval with calibrated routing, richer investigation UI and tested operational SLOs.
