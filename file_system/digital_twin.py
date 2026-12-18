"""Observed workload calibration and bounded counterfactual interventions.

A replay-derived workload profile is not a production digital twin. It supplies
explicit empirical observations and exposes uncertainty rather than inventing
durations or failure probabilities when evidence is sparse.
"""
import json
from statistics import median
from collections import defaultdict
from .kernel import digest,integer
from .policy import require,Invalid,Conflict
from .projection import replay
from .counterfactual import validate_scenario,world,_trial,_summary,_tail,POLICIES

def profile(kernel,p,*,through=None,limit=128):
    require(p,"admin","reviewer")
    integer(limit,6,500)
    with kernel.transaction(write=False) as db:
        head=kernel._verify_ledger(db,p.tenant)
        if through is None:
            row=db.execute("SELECT seq,at_ns,digest FROM events WHERE tenant=? AND kind='projection.commit' ORDER BY seq DESC LIMIT 1",(p.tenant,)).fetchone()
        else:
            integer(through,1,head["seq"])
            row=db.execute("SELECT seq,at_ns,digest FROM events WHERE tenant=? AND seq=? AND kind='projection.commit'",(p.tenant,through)).fetchone()
        if not row:
            raise Conflict("sealed cursor required")
        cursor=dict(row)
        state=replay(db,p.tenant,through=cursor["seq"])
        reviews=sorted(state["task_reviews"].values(),key=lambda x:(x["observed_ns"],x["task_id"],x["fence"]))[-limit:]
        observations=[]
        for review in reviews:
            task=state["tasks"].get((p.tenant,review["task_id"]))
            if not task or task["fence"]!=review["fence"] or task["state"] not in {"complete","failed"}:
                continue
            facts=json.loads(review["evidence"])
            metrics=json.loads(review["metrics"])
            observations.append({"task_id":review["task_id"],"crew":review["crew"],"fence":review["fence"],
                                 "observed_ns":review["observed_ns"],"elapsed_ns":facts["elapsed_ns"],
                                 "success":task["state"]=="complete","quality":metrics["quality"],
                                 "evidence_digest":digest(facts)})
        # Chronological split; equal timestamps cannot appear on opposite sides.
        split=observations[max(0,(len(observations)*2)//3-1)]["observed_ns"] if observations else 0
        calibration=[x for x in observations if x["observed_ns"]<=split]
        holdout=[x for x in observations if x["observed_ns"]>split]
        def summarize(data):
            by_crew=defaultdict(list)
            for x in data:
                by_crew[x["crew"]].append(x)
            result={}
            for crew,items in by_crew.items():
                if len(items)<3:
                    result[crew]={"samples":len(items),"state":"insufficient"}
                    continue
                durations=sorted(x["elapsed_ns"] for x in items)
                result[crew]={"samples":len(items),"state":"observed","median_ns":int(median(durations)),
                              "min_ns":durations[0],"max_ns":durations[-1],
                              "success_ppm":round(sum(x["success"] for x in items)*1_000_000/len(items)),
                              "mean_quality":round(sum(x["quality"] for x in items)/len(items),2)}
            return result
        return {"cursor":cursor,"split_ns":split,"calibration":summarize(calibration),"holdout":summarize(holdout),
                "calibration_digest":digest(calibration),"holdout_digest":digest(holdout),
                "calibration_count":len(calibration),"holdout_count":len(holdout),
                "limitations":"Observed reviewed tasks only; selection bias and unreviewed outcomes are not modeled."}

def intervene(scenario,intervention,*,policy="fifo",seed,trials=128):
    """Paired structural intervention on one explicit simulated assumption."""
    validate_scenario(scenario)
    integer(seed,0,2**63-1)
    integer(trials,32,512)
    if policy not in POLICIES or not isinstance(intervention,dict):
        raise Invalid("invalid intervention")
    modified=json.loads(json.dumps(scenario))
    kind=intervention.get("kind")
    if kind=="capacity" and set(intervention)=={"kind","crew","slots"}:
        crew=intervention["crew"]
        if crew not in modified["capacity"]:
            raise Invalid("unknown crew")
        modified["capacity"][crew]=integer(intervention["slots"],1,16)
    elif kind=="budget" and set(intervention)=={"kind","units"}:
        modified["budget"]=integer(intervention["units"],0,10**9)
    elif kind=="shock" and set(intervention)=={"kind","ppm","multiplier"}:
        modified["shock_ppm"]=integer(intervention["ppm"],0,1_000_000)
        modified["shock_multiplier"]=integer(intervention["multiplier"],1,8)
    else:
        raise Invalid("unsupported intervention")
    validate_scenario(modified)
    baseline=[]
    treatment=[]
    for trial in range(trials):
        before,_=world(scenario,seed,trial)
        after,_=world(modified,seed,trial)
        baseline.append(_trial(scenario,before,policy))
        treatment.append(_trial(modified,after,policy))
    deltas=[b["value"]-a["value"] for a,b in zip(baseline,treatment)]
    return {"baseline":_summary(baseline),"intervention":_summary(treatment),
            "delta_mean":round(sum(deltas)/trials,6),"delta_worst_decile":round(_tail(deltas),6),
            "wins":sum(x>0 for x in deltas),"losses":sum(x<0 for x in deltas),
            "baseline_digest":digest(scenario),"intervention_digest":digest(modified),
            "paired_digest":digest([baseline,treatment]),
            "interpretation":"Intervention effect inside the specified synthetic model, not identified real-world causation."}
