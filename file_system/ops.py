"""Tenant-scoped aggregate control plane, never raw private memory or secrets."""
from collections import Counter
from .policy import require
from .projection import verify

def summary(kernel,p):
    require(p,"admin","reviewer","orchestrator")
    with kernel.transaction(write=False) as db:
        tenant=p.tenant
        head=kernel._verify_ledger(db,tenant)
        projections=verify(db,tenant)
        tasks=Counter(dict(row)["state"] for row in db.execute("SELECT state FROM tasks WHERE tenant=?",(tenant,)))
        calls=Counter(dict(row)["state"] for row in db.execute("SELECT state FROM calls WHERE tenant=?",(tenant,)))
        approvals=Counter(dict(row)["state"] for row in db.execute("SELECT state FROM approvals WHERE tenant=?",(tenant,)))
        models=Counter(row["state"] for row in db.execute("SELECT state FROM model_runs WHERE tenant=?",(tenant,)))
        plans=Counter(row["state"] for row in db.execute("SELECT state FROM plan_runs WHERE tenant=?",(tenant,)))
        improvements=Counter(row["state"] for row in db.execute("SELECT state FROM improvement_runs WHERE tenant=?",(tenant,)))
        repairs=Counter(row["state"] for row in db.execute("SELECT state FROM repair_runs WHERE tenant=?",(tenant,)))
        holds=Counter(row["state"] for row in db.execute("SELECT state FROM agent_holds WHERE tenant=?",(tenant,)))
        rollouts=Counter(row["state"] for row in db.execute("SELECT state FROM rsi_rollouts WHERE tenant=?",(tenant,)))
        incidents=Counter(row["state"] for row in db.execute("SELECT state FROM healing_incidents WHERE tenant=?",(tenant,)))
        circuits=Counter(row["state"] for row in db.execute("SELECT state FROM adapter_circuits WHERE tenant=?",(tenant,)))
        effects=Counter(row["state"] for row in db.execute("SELECT state FROM effect_outbox WHERE tenant=?",(tenant,)))
        qualification=Counter(row["state"] for row in db.execute("SELECT state FROM qualification_runs WHERE tenant=?",(tenant,)))
        forecasts=Counter(row["state"] for row in db.execute("SELECT state FROM forecast_batches WHERE tenant=?",(tenant,)))
        shadow=Counter(row["state"] for row in db.execute("SELECT state FROM shadow_studies WHERE tenant=?",(tenant,)))
        drills=Counter(row["state"] for row in db.execute("SELECT state FROM recovery_drills WHERE tenant=?",(tenant,)))
        research=Counter(row["state"] for row in db.execute("SELECT state FROM research_portfolios WHERE tenant=?",(tenant,)))
        genomes=Counter(row["state"] for row in db.execute("SELECT state FROM recovery_genomes WHERE tenant=?",(tenant,)))
        trust=Counter()
        stale=0
        for row in db.execute("SELECT level,updated_ns FROM trust WHERE tenant=?",(tenant,)):
            trust[str(row["level"])]+=1
            stale+=int(not 0<=kernel.clock()-row["updated_ns"]<=24*3600*10**9)
        remaining=db.execute("SELECT COALESCE(SUM(remaining),0) FROM budgets WHERE tenant=?",(tenant,)).fetchone()[0]
        latest=db.execute("""SELECT m.state,COUNT(*) AS count FROM memory m WHERE tenant=?
                            AND NOT EXISTS(SELECT 1 FROM memory n WHERE n.tenant=m.tenant AND n.path=m.path AND n.version>m.version)
                            AND (m.expires_ns IS NULL OR m.expires_ns>?) GROUP BY m.state""",(tenant,kernel.clock()))
        memory={r["state"]:r["count"] for r in latest}
        return {"tenant":tenant,"ledger":head,"projection_counts":projections,"tasks":dict(tasks),
                "calls":dict(calls),"approvals":dict(approvals),"trust_levels":dict(trust),
                "stale_assessments":stale,"budget_remaining":remaining,"current_memory":memory,
                "models":dict(models),"plans":dict(plans),"improvements":dict(improvements),"repairs":dict(repairs),"holds":dict(holds),"rollouts":dict(rollouts),"incidents":dict(incidents),"circuits":dict(circuits),"effects":dict(effects),"qualification":dict(qualification),"forecasts":dict(forecasts),"shadow_studies":dict(shadow),"recovery_drills":dict(drills),"research_portfolios":dict(research),"recovery_genomes":dict(genomes),"can_snapshot":p.role in {"admin","reviewer"}}
