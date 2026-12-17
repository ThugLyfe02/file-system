"""Observed governance warning indicators; explicitly not a calibrated forecast."""
import json
from .kernel import integer
from .policy import require,identifier
from .vibe import DAY,Performance

def signals(kernel,p,subject,*,days=7):
    require(p,"admin","reviewer","orchestrator")
    identifier(subject)
    integer(days,1,14)
    with kernel.transaction(write=False) as db:
        now=kernel.clock()
        boundary=now-days*DAY
        start=boundary-days*DAY
        rows=db.execute("""SELECT * FROM task_reviews WHERE tenant=? AND subject=?
                          AND observed_ns>? AND observed_ns<=? ORDER BY observed_ns""",
                        (p.tenant,subject,start,now)).fetchall()
        def summarize(selected):
            metrics=[json.loads(x["metrics"]) for x in selected]
            return {"reviewed":len(metrics),
                    "governance":round(sum(m["governance"] for m in metrics)/len(metrics),2) if metrics else None,
                    "quality":round(sum(m["quality"] for m in metrics)/len(metrics),2) if metrics else None,
                    "reliability":round(sum(m["reliability"] for m in metrics)/len(metrics),2) if metrics else None,
                    "violations":sum(m["severity"]!="none" for m in metrics)}
        recent=summarize([r for r in rows if r["observed_ns"]>boundary])
        prior=summarize([r for r in rows if r["observed_ns"]<=boundary])
        warnings=[]
        if recent["reviewed"]<3 or prior["reviewed"]<3:
            warnings.append("insufficient_trend_evidence")
        else:
            for name in ("governance","quality","reliability"):
                if recent[name]-prior[name]<=-10:
                    warnings.append(name+"_deterioration")
        if recent["violations"]:
            warnings.append("recent_governance_findings")
        current=Performance(kernel)._assessment(db,p,subject)
        if current["reviewed"]!=current["terminal_tasks"]:
            warnings.append("incomplete_outcome_reviews")
        if current["held"]:
            warnings.append("active_hold")
        running=db.execute("SELECT COUNT(*) FROM tasks WHERE tenant=? AND owner=? AND state='running' AND lease_ns<=?",
                           (p.tenant,subject,now)).fetchone()[0]
        if running:
            warnings.append("expired_running_leases")
        return {"subject":subject,"days_per_window":days,"recent":recent,"prior":prior,
                "expired_running_leases":running,"qualification":current,"warnings":warnings,
                "method":"observed-window-comparison-v1","prediction":False}
