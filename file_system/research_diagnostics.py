"""Read-only RSI evidence bottlenecks and diminishing-return diagnostics.

This links prior evidence systems to operator research decisions without
inventing expected utility, dispatching work, or changing operational policy.
"""
import json
from .kernel import digest, integer
from .policy import require, CREWS, Invalid, IntegrityError
from .projection import verify
from .lineage import _terminal, METRICS
from .fitness import _read as read_fitness

VERSION = "research-diagnostics-v1"


def diagnose(kernel, p, crew, *, history_size=3):
    require(p, "admin", "reviewer", "orchestrator")
    if crew not in CREWS:
        raise Invalid("invalid crew")
    integer(history_size, 3, 8)
    with kernel.transaction(write=False) as db:
        head = kernel._verify_ledger(db, p.tenant)
        verify(db, p.tenant)
        rows = db.execute(
            """SELECT * FROM rsi_rollouts WHERE tenant=? AND crew=? ORDER BY generation DESC LIMIT ?""",
            (p.tenant, crew, history_size),
        ).fetchall()
        observations = []
        recommendations = []
        for row in reversed(rows):
            if row["state"] not in {"completed", "rolled_back"}:
                observations.append({"generation":row["generation"],"state":row["state"],"rollout_id":row["rollout_id"]})
                continue
            terminal = _terminal(db,p,row)
            stage = terminal["stage"]["promoted"]
            retrospective = db.execute(
                "SELECT state,report_hash FROM lineage_reviews WHERE tenant=? AND rollout_id=?",
                (p.tenant,row["rollout_id"]),
            ).fetchone()
            observations.append({
                "generation":row["generation"],"rollout_id":row["rollout_id"],"state":row["state"],
                "terminal_digest":digest(terminal),"promoted":stage,
                "retrospective":dict(retrospective) if retrospective else None,
            })
        comparable = [
            row for row in observations if row["state"] == "completed"
            and row["promoted"]["reviewed"] >= 3 and row["promoted"]["unreviewed"] == 0
        ]
        consecutive = len(comparable) == history_size and all(
            b["generation"] == a["generation"]+1 for a,b in zip(comparable,comparable[1:]))
        trend = "insufficient_comparable_generations"
        if consecutive:
            no_positive = all(all(o["promoted"]["mean_delta"][name] <= 0 for name in METRICS) for o in comparable)
            any_regression = any(any(o["promoted"]["mean_delta"][name] < 0 for name in METRICS) for o in comparable)
            trend = "repeated_nonpositive_observed_deltas" if no_positive else (
                "mixed_observed_deltas" if any_regression else "nonnegative_observed_deltas")
        if trend == "repeated_nonpositive_observed_deltas":
            recommendations.append({"kind":"reassess_hypothesis","reason":"Repeated nonpositive observed stage deltas; investigate workload and alternative hypotheses."})
        if observations and observations[-1]["state"] == "rolled_back":
            recommendations.append({"kind":"recovery_review","reason":"Latest generation rolled back; review sealed terminal evidence before further research."})
        if any(o.get("promoted",{}).get("unreviewed",0) for o in observations):
            recommendations.append({"kind":"outcome_coverage","reason":"Terminal-time outcome coverage is incomplete."})
        if any("terminal_digest" in o and (not o["retrospective"] or o["retrospective"]["state"]!="reviewed") for o in observations):
            recommendations.append({"kind":"independent_retrospective","reason":"At least one terminal generation lacks an accepted retrospective."})
        study = db.execute(
            """SELECT study_id FROM fitness_studies WHERE tenant=? AND crew=? ORDER BY json_extract(spec,'$.start_ns') DESC,study_id DESC LIMIT 1""",
            (p.tenant,crew),
        ).fetchone()
        fitness = None
        if study:
            row,spec,report = read_fitness(db,p,study["study_id"])
            fitness = {"study_id":row["study_id"],"state":row["state"],"report_digest":row["report_hash"],
                       "classification":report["classification"] if report else None}
        if not fitness:
            recommendations.append({"kind":"fitness_baseline","reason":"No prospectively registered architecture fitness study."})
        elif fitness["classification"] in {"inconclusive","regression_or_guardrail"}:
            recommendations.append({"kind":"fitness_evidence","reason":"Latest fitness report has incomplete evidence or guardrail failures."})
        return {"version":VERSION,"head":head,"crew":crew,"observations":observations,
                "trend":trend,"fitness":fitness,"recommendations":recommendations,
                "limitations":"Different workload cohorts and baselines; no causal estimate, forecast, or automatic policy selection.",
                "execution":False}
