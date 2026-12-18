"""Transactional before/after journal, bound to the existing tenant audit chain.

The journal contains private data; only digests are published in audit events.
It is a recovery substrate, not an independent security boundary.
"""
import json
from .policy import IntegrityError, Invalid, require

TABLES = {
    "memory": ("tenant", "path", "version", "body", "source", "state", "author", "digest", "expires_ns"),
    "trust": ("tenant", "subject", "score", "level", "updated_ns"),
    "budgets": ("tenant", "subject", "remaining"),
    "calls": ("tenant", "call_id", "subject", "service", "request_hash", "units", "state", "result"),
    "tasks": ("tenant", "task_id", "crew", "payload", "dependencies", "state", "owner", "fence", "lease_ns", "result", "attempts"),
    "approvals": ("tenant", "approval_id", "subject", "service", "request_hash", "expires_ns", "requested_by", "approved_by", "state"),
    "object_blobs": ("tenant","key_id","object_id","size_bytes","nonce","ciphertext"),
    "object_refs": ("tenant","path","version","key_id","object_id","state","author","media_type","source","expires_ns"),
    "plan_runs": ("tenant","plan_id","creator","spec","spec_hash","state","reviewer"),
    "model_runs": ("tenant","run_id","subject","provider","request_hash","evidence","state","result"),
    "agent_manifests": ("tenant","subject","version","manifest","manifest_hash","state","author","reviewer"),
    "tenant_enforcement": ("tenant","enabled_ns","actor"),
    "agent_holds": ("tenant","subject","state","actor","reason","updated_ns"),
    "task_reviews": ("tenant","task_id","fence","subject","crew","reviewer","observed_ns","metrics","critical","evidence"),
    "memory_proposals": ("tenant","proposal_id","author","spec","spec_hash","state","reviewer"),
    "federation_bundles": ("tenant","bundle_id","direction","peer","bundle_digest","created_ns"),
    "capability_grants": ("tenant","grant_id","subject","claims","token_hash","state"),
    "improvement_runs": ("tenant","experiment_id","author","spec","spec_hash","state","reviewer","report","report_hash"),
    "repair_runs": ("tenant","repair_id","author","spec","spec_hash","state","reviewer"),
    "rsi_rollouts": ("tenant","rollout_id","crew","generation","experiment_id","spec","spec_hash","state","author","expires_ns","reviewer","reason"),
    "rsi_observations": ("tenant","rollout_id","task_id","fence","stage","claimed_ns"),
    "healing_incidents": ("tenant","incident_id","kind","resource","fence","reason","state","evidence","evidence_hash","opened_ns","reviewer","resolution"),
    "adapter_circuits": ("tenant","kind","adapter","state","failures","retry_ns","updated_ns","probe_id"),
    "learning_bundles": ("tenant","bundle_id","direction","peer","content","bundle_hash","state","author","reviewer"),
    "forecast_batches": ("tenant","batch_id","crew","author","spec","spec_hash","state","reviewer","report","report_hash","settled_seq","due_ns"),
    "maintenance_portfolios": ("tenant","portfolio_id","author","spec","spec_hash","state","reviewer","reason"),
    "fitness_studies": ("tenant","study_id","crew","author","spec","spec_hash","state","reviewer","report","report_hash"),
    "lineage_reviews": ("tenant","review_id","rollout_id","author","spec","spec_hash","state","reviewer","report","report_hash"),
    "recovery_genomes": ("tenant","genome_id","author","spec","spec_hash","state","reviewer","reason"),
    "research_portfolios": ("tenant","portfolio_id","author","spec","spec_hash","state","reviewer","reason"),
    "recovery_drills": ("tenant","drill_id","author","spec","spec_hash","state","reviewer","report","report_hash"),
    "shadow_studies": ("tenant","study_id","crew","author","spec","spec_hash","state","approver","evaluator","report","report_hash","expires_ns"),
    "shadow_members": ("tenant","study_id","batch_id","ordinal"),
    "forecast_members": ("tenant","batch_id","task_id","fence"),
    "qualification_runs": ("tenant","qualification_id","experiment_id","author","spec","spec_hash","state","reviewer","report","report_hash","created_ns"),
    "effect_outbox": ("tenant","effect_id","subject","crew","task_id","task_fence","sink","key_id","spec","request_hash","manifest_hash","state","dispatch_fence","dispatcher","dispatch_until_ns","receipt","reason","deadline_ns"),
}
KEYS = {"memory": ("tenant", "path", "version"), "trust": ("tenant", "subject"),
        "budgets": ("tenant", "subject"), "calls": ("tenant", "call_id"),
        "tasks": ("tenant", "task_id"), "approvals": ("tenant", "approval_id"),
        "object_blobs": ("tenant","key_id","object_id"), "object_refs": ("tenant","path","version"),
        "plan_runs": ("tenant","plan_id"), "model_runs": ("tenant","run_id"),
        "agent_manifests": ("tenant","subject","version"),"tenant_enforcement": ("tenant",),
        "agent_holds": ("tenant","subject"),"task_reviews": ("tenant","task_id","fence"),
        "memory_proposals": ("tenant","proposal_id"),"federation_bundles": ("tenant","bundle_id","direction"),
        "capability_grants": ("tenant","grant_id"), "improvement_runs": ("tenant","experiment_id"), "repair_runs": ("tenant","repair_id"), "rsi_rollouts": ("tenant","rollout_id"), "rsi_observations": ("tenant","rollout_id","task_id","fence"), "healing_incidents": ("tenant","incident_id"), "adapter_circuits": ("tenant","kind","adapter"), "learning_bundles": ("tenant","bundle_id","direction"), "effect_outbox": ("tenant","effect_id"),"qualification_runs": ("tenant","qualification_id"),"forecast_batches": ("tenant","batch_id"),"forecast_members": ("tenant","task_id","fence"),"shadow_studies": ("tenant","study_id"),"shadow_members": ("tenant","batch_id"),"recovery_drills": ("tenant","drill_id"),"research_portfolios": ("tenant","portfolio_id"),"recovery_genomes": ("tenant","genome_id"),"lineage_reviews": ("tenant","review_id"), "fitness_studies": ("tenant","study_id"), "maintenance_portfolios": ("tenant","portfolio_id")}

def install(db):
    db.executescript("""
      CREATE TABLE IF NOT EXISTS projection_pending(
        id INTEGER PRIMARY KEY AUTOINCREMENT, tenant TEXT NOT NULL,
        table_name TEXT NOT NULL, before_json TEXT, after_json TEXT
      );
      CREATE TABLE IF NOT EXISTS projection_journal(
        tenant TEXT NOT NULL, event_seq INTEGER NOT NULL, ordinal INTEGER NOT NULL,
        table_name TEXT NOT NULL, before_json TEXT, after_json TEXT,
        PRIMARY KEY(tenant,event_seq,ordinal),
        FOREIGN KEY(tenant,event_seq) REFERENCES events(tenant,seq)
      );
      CREATE TRIGGER IF NOT EXISTS projection_no_update BEFORE UPDATE ON projection_journal
      BEGIN SELECT RAISE(ABORT,'append only'); END;
      CREATE TRIGGER IF NOT EXISTS projection_no_delete BEFORE DELETE ON projection_journal
      BEGIN SELECT RAISE(ABORT,'append only'); END;
    """)
    for table, columns in TABLES.items():
        before = "json_object(" + ",".join(f"'{c}',OLD.{c}" for c in columns) + ")"
        after = "json_object(" + ",".join(f"'{c}',NEW.{c}" for c in columns) + ")"
        for op, old, new, tenant in [
            ("INSERT", "NULL", after, "NEW.tenant"),
            ("UPDATE", before, after, "OLD.tenant"),
            ("DELETE", before, "NULL", "OLD.tenant"),
        ]:
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS journal_{table}_{op}
                AFTER {op} ON {table}
                BEGIN INSERT INTO projection_pending(tenant,table_name,before_json,after_json)
                VALUES({tenant},'{table}',{old},{new}); END""")

def pending_empty(db):
    if db.execute("SELECT 1 FROM projection_pending LIMIT 1").fetchone():
        raise IntegrityError("unsealed projection mutation detected")

def normalized(row):
    return {"table": row["table_name"],
            "before": json.loads(row["before_json"]) if row["before_json"] is not None else None,
            "after": json.loads(row["after_json"]) if row["after_json"] is not None else None}

def seal(kernel, db, principal):
    from .kernel import digest
    rows = db.execute("SELECT * FROM projection_pending ORDER BY id").fetchall()
    if not rows:
        return
    if principal is None or any(row["tenant"] != principal.tenant for row in rows):
        raise IntegrityError("projection mutation without matching actor")
    changes = [normalized(row) for row in rows]
    seq = kernel._event(db, principal, "projection.commit",
                        {"count": len(changes), "digest": digest(changes)})
    for ordinal, row in enumerate(rows):
        db.execute("INSERT INTO projection_journal VALUES (?,?,?,?,?,?)",
                   (principal.tenant, seq, ordinal, row["table_name"], row["before_json"], row["after_json"]))
    db.execute("DELETE FROM projection_pending")

def row_key(table, item, tenant):
    if not isinstance(item, dict) or set(item) != set(TABLES[table]) or item["tenant"] != tenant:
        raise IntegrityError("projection row shape or tenant mismatch")
    return tuple(item[k] for k in KEYS[table])

def replay(db, tenant, *, through=None):
    """Rebuild a tenant's operational projections from sealed changes.

    No network actions are executed and no database rows are mutated.
    """
    from .kernel import digest, integer
    pending_empty(db)
    if through is not None:
        integer(through, 0, 2**63-1)
    ceiling = through if through is not None else 2**63-1
    state = {table: {} for table in TABLES}
    events = db.execute("SELECT seq,payload FROM events WHERE tenant=? AND kind='projection.commit' AND seq<=? ORDER BY seq",
                        (tenant, ceiling))
    seen = set()
    for event in events:
        rows = db.execute("SELECT * FROM projection_journal WHERE tenant=? AND event_seq=? ORDER BY ordinal",
                          (tenant,event["seq"])).fetchall()
        changes = [normalized(row) for row in rows]
        payload = json.loads(event["payload"])
        if payload != {"count":len(changes),"digest":digest(changes)} or not changes:
            raise IntegrityError("projection event digest mismatch")
        for ordinal, (row, change) in enumerate(zip(rows, changes)):
            if row["ordinal"] != ordinal:
                raise IntegrityError("projection ordinal gap")
            seen.add((event["seq"], ordinal))
            table = change["table"]
            if table not in TABLES:
                raise IntegrityError("unknown projection table")
            before, after = change["before"], change["after"]
            if before is None and after is None:
                raise IntegrityError("empty projection change")
            before_key = row_key(table, before, tenant) if before is not None else None
            after_key = row_key(table, after, tenant) if after is not None else None
            if before_key is not None:
                if state[table].get(before_key) != before:
                    raise IntegrityError("projection before-image mismatch")
                del state[table][before_key]
            if after_key is not None:
                if after_key in state[table]:
                    raise IntegrityError("projection duplicate key")
                state[table][after_key] = after
    actual = {(r["event_seq"],r["ordinal"]) for r in db.execute(
        "SELECT event_seq,ordinal FROM projection_journal WHERE tenant=? AND event_seq<=?", (tenant,ceiling))}
    if actual != seen:
        raise IntegrityError("unbound projection journal entries")
    return state

def current(db, tenant):
    state = {}
    for table in TABLES:
        state[table] = {}
        for row in db.execute(f"SELECT * FROM {table} WHERE tenant=?", (tenant,)):
            item = dict(row)
            state[table][row_key(table,item,tenant)] = item
    return state

def verify(db, tenant):
    expected = replay(db, tenant)
    if expected != current(db, tenant):
        raise IntegrityError("materialized projection diverges from journal; legacy state needs explicit migration")
    return {table: len(rows) for table,rows in expected.items()}

def snapshot(kernel, p, through=None):
    """Metadata-only counterfactual state summary; no raw private data exported."""
    from .kernel import digest
    require(p, "admin", "reviewer")
    with kernel.transaction(write=False) as db:
        head = kernel._verify_ledger(db,p.tenant)
        if through is not None and (type(through) is not int or not 0 <= through <= head["seq"]):
            raise Invalid("invalid replay cursor")
        last = db.execute("SELECT MAX(seq) AS seq FROM events WHERE tenant=? AND kind='projection.commit'",(p.tenant,)).fetchone()["seq"]
        cursor = (last or 0) if through is None else through
        # Only sealed transaction boundaries are externally supported.
        if cursor and not db.execute("SELECT 1 FROM events WHERE tenant=? AND seq=? AND kind='projection.commit'",
                                     (p.tenant,cursor)).fetchone():
            raise Invalid("cursor must identify a sealed projection event")
        state = replay(db,p.tenant,through=cursor)
        tables = {table: {"rows":len(rows),"digest":digest([rows[k] for k in sorted(rows)])}
                  for table,rows in state.items()}
        return {"tenant":p.tenant,"through":cursor,"tables":tables,"digest":digest(tables)}
