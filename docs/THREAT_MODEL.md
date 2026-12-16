# Threat model and release gates

Assume malicious input, confused-deputy attempts, unauthorized API callers, cross-tenant resource guesses, duplicate requests, interrupted worker processes, resource contention, and accidental database changes.

| Threat | Implemented mitigation | Residual risk |
|---|---|---|
| Path traversal | Strict ASCII logical path validation; no host path mapping | Logical authorization policy must evolve with zones |
| Tenant escape | Server-bound principal, tenant-qualified queries | Host/DB administrator compromise |
| Prompt or memory poisoning | Quarantine, independent review, provenance, inert excerpts | Review may miss malicious content; no model sandbox yet |
| Concurrent state loss | BEGIN IMMEDIATE and expected-version checks | SQLite single-writer throughput |
| Duplicate external effect | Durable idempotency reservation | Adapter-side exactly-once not guaranteed |
| Budget overspend | Atomic conditional debit | Admin budget resets are privileged and audited |
| Stale worker result | Lease expiration and fencing token | Side effects outside gateway not controlled |
| Audit mutation | Append-only triggers, hash linkage, external checkpoint | DB owner can disable triggers; checkpoint key compromise |
| Fact contradiction | Explicit unknown/conflicted outcomes | Approved sources can be wrong |
| Credential theft | High-entropy tokens, digest storage, local-only HTTP | No built-in rotation/OIDC, TLS or rate limiting |
| Sensitive retention | TTL hides expired data | Physical deletion, hold and retention policy pending |

Do not expose the reference HTTP server directly to a network. Production rollout requires a hardened service identity plane, TLS, encryption, per-tenant key management, deployment isolation, stronger review workflows, independent monitoring and penetration testing. Do not treat this repository as SOC 2, ISO or statutory compliance evidence by itself.

Test suite exercises authorization, isolation, optimistic concurrency, retry fencing, budget races, duplicate dispatch, checkpoint verification and evidence conflict. It does not establish production security.
