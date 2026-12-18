# Delivery roadmap

The first pull request is intentionally a local, runnable kernel with no paid provider dependency. It implements the fundamental data and control planes rather than claiming to recreate a mature deployed enterprise platform.

## Phase 1: foundation (initial pull request)
- Versioned logical memory and tenant-scoped permissions.
- Quarantine and independent review.
- Lexical context and bitemporal structured fact resolution.
- Trust calculation, allowlisted local calls, quotas and idempotency.
- Durable DAG, lease fencing, bounded attempts.
- Event chain, authenticated checkpoints and memory integrity checks.
- Local authenticated API and regression tests.

## Phase 2: production storage and operational resilience
- Migration framework, Postgres row-level security and independent tenant schemas.
- Content-addressed object storage for large artifacts.
- Projection replay with versioned events, restore drills and externally witnessed public-key checkpoints.
- Expiration/deletion workflows, backups, legal holds, retention policy.
- Bounded query plans, throughput tests and failure injection.

## Phase 3: institutional intelligence
- Hybrid semantic/lexical retrieval with calibrated reranking.
- Evidence-linked graph traversal, typed relation schemas, source credibility and explicit contradiction handling.
- Offline evaluation corpus, review feedback and controlled memory consolidation.
- Read-only connector ingestion with consent, provenance and deletion synchronization.
- Model provider adapters and context assembly with model-independent policy enforcement.

## Phase 4: distributed agents and oversight
- Worker execution sandbox, service-specific approvals, secret broker, verified connector adapters.
- Distributed queue, renewal/heartbeat, reconciliation for interrupted dispatch, side-effect fencing.
- Human workbench and operation approval queues; independent policy administration.
- Evidence-backed assessment and governance-score calibration.
- Tenant rollout, monitoring, recovery drills, security review and compliance mapping.

Exit gates are evidence, not line count: repeatable tests, backup restoration, measured latency/throughput, explicit threat model closure, model evaluation and operational approval. No external action is enabled merely because a trust score is high.

## Phase 2 increment

Implemented reference-grade replay verification, authenticated public-key witnesses, verified backups, action approvals, worker renewal/cancellation, bounded hybrid retrieval, typed graph traversal, offline evaluation and synthetic scheduling comparison. Added aggregate operations API and isolated PostgreSQL RLS proof. These are testable increments, not completion of all production gates.

## Phase 3 increment

Implemented encrypted tenant artifact content, evidence-bounded inference protocol, independent plan review and atomic task materialization, separate multi-session Postgres queue, local operator console and measurable exact-identifier retrieval qualification. The release remains a reference implementation; PostgreSQL queue integration, external provider onboarding and clustered deployment are future gates.

## Phase 4 increment

Implemented declarative agent manifests, opt-in strict policy enforcement, observed
task outcome assessment, strategic intake, persistent governance holds, review-backed
consolidation, recursive evidence freshness, offline signed federation and request-
bound capability tickets. Next production gates: integrated durable Postgres storage,
real identity/provider integration, managed signing-key rotation, cross-process load
and crash tests, independent security review and calibrated outcome datasets.

## Phase 5 increment

Implemented paired stress evaluation and advisory improvement qualification,
review-bound exact-quote repair, historical eligibility and decision dependency
reconstruction, adversarial policy checks, exact bounded maximin allocation,
observed governance trend indicators, execution-time evidence validation and
a dependency-aware distributed queue reference. Next gates: empirical scenario
calibration, independent real workload corpora, full transactional PostgreSQL
kernel migration, policy formalization beyond bounded probes and managed key rotation.

## Phase 6 increment

Implemented bounded actual scheduler adaptation, independently governed canary
and promotion, persistent automatic rollback, generation chaining, durable
incident recovery and independent verification, ambiguous-dispatch fencing,
persistent adapter breakers, chronological workload profiles, model-relative
interventions, policy mutation testing, knowledge-health indicators and offline
signed decision/aggregate learning exchange. Full unified PostgreSQL storage,
external-effect recovery, empirical rollout calibration, production operations
and statistical/formal assurance remain independent gates.

## Phase 7: irreversible-effect safety and challenge qualification

Implemented in the local reference kernel: independent effect commit domain,
durable intent, authenticated receipt, terminal tombstone, no blind replay,
six-family synthetic qualification, strict rollout gate and offline
exact-witness reconstruction. See [Phase 7](PHASE7.md). Remaining work is
multi-host target durability, production adapter contracts, independent
external witnesses, real-world controlled evaluation and unified PostgreSQL
migration; none is implied by the local reference implementation.

## Phase 8: prospective measurement and independent witnesses

Local reference implementations now support prospective reliability scoring,
incident signature analysis, dependency blast radius, offline multi-witness
certificates, receipt inventory inspection and observational RSI diagnostics.
Production deployment of independent witness/target domains, causal
workload-level experimentation and calibrated operational remediation remain
open. See [Phase 8](PHASE8.md).

## Phase 9: improvement research and recovery evidence

Implemented prospective shadow model scoring, isolated real-kernel recovery
drills, reviewed historical recovery genomes, temporal knowledge difference
analysis and evidence-directed research planning. No automatic research
dispatch or model substitution. Production randomized experiments, calibrated
forecasting, distributed infrastructure and unified PostgreSQL storage
remain separate milestones. See [Phase 9](PHASE9.md).

## Phase 10: accumulated evidence and architecture fitness

Implemented terminal RSI lineage, optional independently reviewed successor
gate, claim-time opportunity accounting, revision survival and prospective
architecture fitness with read-only research diagnostics. Next, benchmark
capture overhead, develop workload-matched controlled studies, validate
calibration on external representative workloads and evaluate retention
strategies with authenticated historical archives. These are not complete
production milestones. See [Phase 10](PHASE10.md).

## Phase 11: institutional resilience

Implemented sealed incident recovery cohorts, budgeted dependency-aware
maintenance, observed profile-standardized fitness analysis, paired synthetic
watchdog cadence testing and a local decision-capture overhead benchmark.
Next: representative external workload studies, independent recovery target
domains, scalable verified analytics and storage compaction, evaluated
with explicit coverage and performance gates. See [Phase 11](PHASE11.md).

## Phase 12: institutional intelligence accounting

Implemented stable sealed intelligence debt transitions and investigation
allocation, prior-reviewed exact revision reuse analytics, common-profile
cross-generation persistence, fixed-outcome historical workload replay and a
bounded local dictionary archive codec with inert verification. Production
retention and encrypted archival workflows, tail-latency scaling and causal
workload studies remain separate milestones. See [Phase 12](PHASE12.md).
