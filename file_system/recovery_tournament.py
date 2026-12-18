"""Finite Pareto tournament on the existing synthetic real-kernel lease fixtures.

No weighted score, production setting mutation, or automated rollout.
"""
from collections import defaultdict
from fractions import Fraction

from .kernel import digest,integer
from .policy import require,Invalid
from .recovery_cadence import WORLDS,_run

VERSION="recovery-tournament-v1"


def _fraction(value):
    return {"numerator":value.numerator,"denominator":value.denominator}


def _dominates(a,b):
    """Conservative world-by-world Pareto ordering on delay and sweep count."""
    left=[(r["detection_delay_seconds"],r["sweep_count"]) for r in a]
    right=[(r["detection_delay_seconds"],r["sweep_count"]) for r in b]
    return (all(x<=y and i<=j for (x,i),(y,j) in zip(left,right))
            and any(x<y or i<j for (x,i),(y,j) in zip(left,right)))


def compare(p,*,cadences,max_worst_delay_seconds=None,max_total_sweeps=None):
    require(p,"admin","reviewer","orchestrator")
    if not isinstance(cadences,list) or not 2<=len(cadences)<=5:
        raise Invalid("two to five distinct cadence settings required")
    for cadence in cadences:
        integer(cadence,1,30)
    if len(set(cadences))!=len(cadences):
        raise Invalid("distinct cadence settings required")
    if max_worst_delay_seconds is not None:
        integer(max_worst_delay_seconds,0,30)
    if max_total_sweeps is not None:
        integer(max_total_sweeps,1,1000)
    results={}
    for cadence in sorted(cadences):
        trials=[_run(lease,phase,cadence) for lease,phase in WORLDS]
        rows={"cadence_seconds":cadence,"worlds":len(trials),"all_safety_checks_passed":all(r["passed"] for r in trials),
              "worst_delay_seconds":max(r["detection_delay_seconds"] for r in trials),
              "mean_delay_seconds":_fraction(Fraction(sum(r["detection_delay_seconds"] for r in trials),len(trials))),
              "total_sweeps":sum(r["sweep_count"] for r in trials),"trial_digest":digest(trials),"trials":trials}
        reasons=[]
        if not rows["all_safety_checks_passed"]:
            reasons.append("safety_failure")
        if max_worst_delay_seconds is not None and rows["worst_delay_seconds"]>max_worst_delay_seconds:
            reasons.append("delay_limit")
        if max_total_sweeps is not None and rows["total_sweeps"]>max_total_sweeps:
            reasons.append("sweep_limit")
        rows["reasons"]=reasons
        rows["eligible"]=not reasons
        results[cadence]=rows
    eligible=[k for k,v in results.items() if v["eligible"]]
    dominators=defaultdict(list)
    for a in eligible:
        for b in eligible:
            if a!=b and _dominates(results[b]["trials"],results[a]["trials"]):
                dominators[a].append(b)
    frontier=[k for k in eligible if not dominators[k]]
    return {"version":VERSION,"world_digest":digest([list(w) for w in WORLDS]),
            "fixture_executions":len(WORLDS)*len(results),"rows":[{**v,"dominated_by":dominators[k]} for k,v in results.items()],
            "frontier":frontier,"disposition":"synthetic_tradeoffs" if frontier else "abstain",
            "limits":{"max_worst_delay_seconds":max_worst_delay_seconds,"max_total_sweeps":max_total_sweeps},
            "execution":False,"limitations":"Fixed single-task synthetic worlds. Sweep count is not measured CPU. No live configuration selected or changed."}
