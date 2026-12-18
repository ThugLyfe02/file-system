# File System

A clean implementation of a governed enterprise agent memory and execution substrate. The initial release is a runnable, dependency-free Python reference platform, not a production SaaS or a full autonomous workforce.

## Quick start

Requires Python 3.11+ with SQLite JSON support. No model credentials or paid services are needed.

```sh
python -m file_system demo
python -m unittest discover -s tests -v
```

The demo creates a temporary tenant, writes quarantined knowledge, obtains independent approval, compiles cited context, evaluates an agent, reserves a service budget, runs a local service through the gateway, completes a durable task, and verifies the resulting audit chain. It does not contact external systems.

## Architecture

```mermaid
flowchart TD
    U[Authenticated client] --> A[Explicit HTTP API]
    A --> P[Identity and operation policy]
    P --> M[Versioned memory and review]
    P --> W[Durable crew DAG]
    P --> G[Service gateway]
    M --> K[Evidence compiler and temporal facts]
    W --> T[Trust assessment]
    G --> T
    G --> B[Atomic budgets and idempotency]
    M --> S[(SQLite WAL)]
    W --> S
    T --> S
    B --> S
    S --> L[Hash-linked event evidence]
    L --> C[Externally retained authenticated checkpoint]
```

- **Memory:** seven logical zones, tenant and crew authorization, optimistic concurrency, immutable versions, review, TTL, provenance.
- **Intelligence:** scoped retrieval with exact revision references, bounded excerpts, temporal fact resolution and contradiction-aware abstention.
- **Governance:** deny-by-default operation policy, independent assessment, trust bands, critical violation breaker.
- **Gateway:** explicit service registry, role/crew permissions, recent trust check, atomic resource reservations, idempotency and conservative reconciliation.
- **Workflow:** five functional crew namespaces, dependency DAG, worker leases, fencing tokens, bounded retries, failed-parent blocking.
- **Audit:** hash-linked append-only database events, authenticated checkpoint verification, memory integrity verification.
- **Interface:** loopback HTTP JSON API with server-side bearer identity mapping, local CLI demo.

## Run the local API

Create high-entropy random tokens offline. Store only SHA-256 token digests as keys in an identity configuration outside the repository. Each value has tenant, subject, role and crew. For local development only, for example generate a token and digest with Python's secrets and hashlib modules. Keep the plaintext token in a client secret store, never in the server config or Git.

```json
{
  "<64 lowercase hex characters>": {
    "tenant": "sandbox",
    "subject": "operator",
    "role": "admin",
    "crew": "operate"
  }
}
```

```sh
python -m file_system serve --database local.db --identities /path/to/local-identities.json
```

Send POST requests to localhost:8765 with Content-Type application/json and Authorization: Bearer TOKEN. No caller-provided identity overrides are accepted. See [API](docs/API.md) and [architecture](docs/ARCHITECTURE.md).

## Boundaries

- Trusted administrators, the process, database credentials and storage are inside the security boundary. SQLite is not a hostile multi-tenant isolation mechanism for users with raw database access.
- A protected checkpoint must be retained independently; a local hash chain alone does not prove that its entire tail was not removed.
- Review is explicit human/operator evidence, not proof of factual truth. Context is data; it must not be interpreted as privileged model instructions.
- Trust metrics are provided by authorized assessors, not inferred automatically. Low trust blocks gateway execution; high trust never bypasses the service allowlist.
- Local adapters only. No emails, financial orders, deployments or external writes are enabled. Remote exactly-once delivery is not promised.
- No production authentication provider, TLS termination, encryption at rest, cluster failover, OS sandbox, regulatory certification or real model runtime is bundled.
- See [threat model](docs/THREAT_MODEL.md) and [delivery roadmap](docs/ROADMAP.md).

## Phase 2 capabilities

- **Projection journal:** transactional before/after images for memory, tasks, trust, budgets, calls and approvals; sealed digest events bind each batch to the audit chain. Historical snapshots expose metadata hashes, not raw private data.
- **Action approval:** independently reviewed exact request digest, expiration, single consumption atomic with reservation, optional active task fencing.
- **Hybrid ranker:** BM25 and signed character-feature vector rank fusion, excerpt offsets, abstention. The local vectors are not trained semantic embeddings.
- **Graph explorer:** typed entity relationships, cycle bounds, provenance, contradictions withheld from traversal.
- **Evaluation:** labeled retrieval cases, evidence leakage and abstention metrics, reproducible candidate comparison; review decisions are logged, never auto-deployed.
- **Witness:** offline Ed25519 signatures and pinned-public-key prefix verification using OpenSSL 3.
- **Recovery:** atomic no-overwrite database backup with full ledger and projection verification before publishing; restore drill.
- **Execution:** fixed pure subprocess capabilities under time/resource limits, no arbitrary shell or code execution. This is not a hardened OS sandbox.
- **Control plane:** aggregate tenant operations status; offline deterministic scheduling counterfactuals without real actions.
- **PostgreSQL proof:** separate automated database-login-bound row-security experiment, not a production storage adapter.

See [Phase 2 design and boundaries](docs/PHASE2.md) before upgrading an existing database.

## Phase 3: governed artifacts, inference and planning

- Optional encrypted artifact vault: AES-256-GCM, per-tenant/key-version HMAC content identities, deduplication, optimistic revisions, quarantine, independent review, retention visibility and external key configuration. Install with `python -m pip install ".[crypto]"`.
- Evidence-bounded provider protocol: local extractive inference reserves resource units, supplies only approved scoped excerpts, validates exact quotation offsets, rejects unsupported output, and rechecks revisions before completion or replay. No external model provider is enabled.
- Reviewable plan compiler: dependency-closure cost selection, current evidence and crew access validation, independent review of the plan digest, atomic DAG materialization.
- Separate PostgreSQL distributed queue: tenant login identities, crew-specific row locking, `FOR UPDATE SKIP LOCKED`, leases, fencing, cancellation, recovery of expired attempts and multi-session CI test.
- Local read-only operations console: open `http://127.0.0.1:8765/console` after starting the reference HTTP server. Use a provisioned operator token.
- Synthetic benchmark: `python scripts/benchmark.py --documents 100 --repetitions 20`; reports measured timing and labeled retrieval qualification, not production performance.

See [Phase 3 design and operating boundaries](docs/PHASE3.md).

## Phase 4 capabilities

- **Versioned agent manifests:** independent activation, per-prefix perception and
  write scopes, provider/service restrictions, strict tenant migration.
- **Evidence-driven VIBE:** strategic intake, outcome-derived reliability and
  efficiency, review completeness, independent suspension and crew rollups.
- **Governed memory learning:** reviewed literal evidence consolidation with
  TTL propagation, recursive freshness and claim-time evidence validation.
- **Offline signed federation:** recipient-bound shared-memory export and
  quarantined import with pinned peer keys and replay protection.
- **Exact-action capabilities:** expiring one-use tickets bound to a worker,
  request, call and lease fence, atomic with governed dispatch reservations.

See [Phase 4 operator guidance](docs/PHASE4.md). The strict controls are opt-in
for legacy tenants; federation is offline and does not supply encrypted transport.

## Phase 5 capabilities

- Paired deterministic stress simulation with common shocks, downside gates and
  independent development/holdout qualification.
- Repair desk for stale literal-evidence consolidations, with atomic review.
- Historical eligible-memory reconstruction and typed decision dependency traces.
- Manifest diff and adversarial policy probes; transparent performance warnings.
- Exact robust allocation under prerequisite, budget and crew constraints.
- PostgreSQL DAG queue proof with dependency failure propagation and idempotency.

See [Phase 5 operator guidance](docs/PHASE5.md). All optimization endorsements are
advisory; no external effect or automatic production policy deployment is enabled.

## Phase 6 capabilities

- **Bounded runtime RSI:** independently reviewed scheduler changes, actual
  exposure records, finite canary/promotion epochs, automatic rollback and
  evidence-linked recursive generations.
- **Transactional self-healing:** expired-lease recovery, cautious containment
  of dispatch ambiguity, independently verified recovery, durable incident desk
  and supervised host watchdog.
- **Persistent adapter circuit breakers:** open/half-open/closed with
  single-flight recovery admission and stale reservation safeguards.
- **Advanced evidence:** sealed workload profiles, paired synthetic
  interventions, policy mutation tests, knowledge-health scanning and
  signed decision/aggregate learning evidence.

See [Phase 6](docs/PHASE6.md) for operator contracts and explicit limitations.

### Phase 7 — independently recoverable effects and challenge-qualified RSI

- Durable effect outbox, exact approvals and budget admission, independent
  fenced dispatch, authenticated target receipts and atomic no-effect seals.
- Precommitted six-family scheduler challenge suites with fail-closed
  qualification and strict-tenant rollout admission.
- Offline witnessed projection reconstruction and finite interleaving model.

See [Phase 7](docs/PHASE7.md) for protocols, failure windows and limitations.

### Phase 8 — prospective intelligence and independent truth

- Immutable prospective reliability cohorts and independently scored outcomes.
- Historical incident signatures, dependency blast radius and verified recovery references.
- Offline Ed25519 witness quorum certificates with durable monotonic heads.
- Independent effect receipt inventory audit and factual RSI matching with missing-outcome bounds.

See [Phase 8](docs/PHASE8.md) for the measurement and deployment boundaries.

### Phase 9 — evidence-directed recursive improvement

- Prospective champion/challenger reliability model research.
- Hermetic actual-kernel recovery fitness drills and reviewed recovery genomes.
- Historical knowledge transition and plan evidence invalidation analysis.
- Evidence-directed research portfolio with independent exact-plan review.

See [Phase 9](docs/PHASE9.md) for protocols, qualification and boundaries.

### Phase 10 — immutable institutional learning

- Sealed RSI generation ancestry and independent retrospective successor evidence.
- Real claim-time decision opportunities with rational priority gaps and factual outcomes.
- Censor-aware trusted-revision lifetime and advisory review cadence.
- Prospective architecture fitness windows with exact no-regression comparisons.
- Evidence-directed research diagnostics with explicit abstention.

See [Phase 10](docs/PHASE10.md) for the evidence protocol and limitations.

### Phase 11 — institutional resilience and evidence economics

- Complete historical incident cohorts with independently verified recovery latency.
- Exact budgeted knowledge review portfolios with unique affected-task coverage.
- Workload-profile standardization of prospectively registered fitness comparisons.
- Paired real-kernel synthetic watchdog-cadence research.
- Repeatable local capture overhead benchmark.

See [Phase 11](docs/PHASE11.md) for protocols and limitations.

### Phase 12 — institutional intelligence accounting

- Historical intelligence debt inventories, transition analysis and budgeted investigation triage.
- Prior-reviewed exact revision reuse associations on fixed fitness cohorts.
- Cross-generation profile-standardized RSI persistence.
- Bounded replay of complete historical workloads using fixed observed outcomes.
- Local dictionary-compressed sealed evidence archive with exact inert replay verification.

See [Phase 12](docs/PHASE12.md) for protocols and engineering boundaries.

Phase 12 also includes a finite Pareto tournament over synthetic recovery
cadences (no live settings are changed).
