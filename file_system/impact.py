"""Matched factual RSI diagnostics with explicit attrition and sensitivity.

The scheduler was not randomized. This analysis does not identify a causal
effect; it is useful for discovering confounding and planning controlled tests.
"""
from collections import defaultdict
import json

from .kernel import digest,integer
from .policy import require,identifier,Denied,Conflict,IntegrityError
from .projection import verify
from .rsi import _spec,_plan_step

MAX_CONTROL=1024
METRICS=("quality","reliability","efficiency","governance")

def _stratum(step,task):
    units=step["units"]
    return (step["risk"],"small" if units<=3 else "medium" if units<=10 else "large",
            "root" if not json.loads(task["dependencies"]) else "dependent")

def _outcome(db,p,task,fence):
    if not task or task["fence"]!=fence:
        return None
    review=db.execute("SELECT * FROM task_reviews WHERE tenant=? AND task_id=? AND fence=?",
                      (p.tenant,task["task_id"],fence)).fetchone()
    if not review:
        return None
    metrics=json.loads(review["metrics"])
    if task["state"] not in {"complete","failed"}:
        raise IntegrityError("review without terminal outcome")
    return {"metrics":metrics,"evidence_digest":digest(json.loads(review["evidence"])),
            "reviewer":review["reviewer"]}

def _bounds(pairs,exposure_count,metric):
    # Worst/best case on the bounded 0..100 scale for every unmatched or
    # unreviewed exposure, rather than quietly discarding unfavorable cases.
    valid=[pair for pair in pairs if pair["exposure_outcome"] and pair["control_outcome"]]
    deltas=[x["exposure_outcome"]["metrics"][metric]-x["control_outcome"]["metrics"][metric] for x in valid]
    missing=exposure_count-len(deltas)
    return {"paired_count":len(deltas),"unresolved_or_unmatched":missing,
            "observed_mean_delta":round(sum(deltas)/len(deltas),4) if deltas else None,
            "all_exposure_lower_bound":round((sum(deltas)-100*missing)/exposure_count,4) if exposure_count else None,
            "all_exposure_upper_bound":round((sum(deltas)+100*missing)/exposure_count,4) if exposure_count else None}

def analyze(kernel,p,rollout_id,*,max_gap_seconds=3600):
    require(p,"admin","reviewer","orchestrator")
    identifier(rollout_id)
    integer(max_gap_seconds,1,86400)
    with kernel.transaction(write=False) as db:
        head=kernel._verify_ledger(db,p.tenant)
        verify(db,p.tenant)
        rollout=db.execute("SELECT * FROM rsi_rollouts WHERE tenant=? AND rollout_id=?",
                          (p.tenant,rollout_id)).fetchone()
        if not rollout:
            raise Denied("rollout unavailable")
        _spec(rollout)
        exposures=db.execute("""SELECT * FROM rsi_observations WHERE tenant=? AND rollout_id=?
                                ORDER BY claimed_ns,task_id,fence""",(p.tenant,rollout_id)).fetchall()
        if not exposures:
            raise Conflict("rollout has no factual exposures")
        start=min(x["claimed_ns"] for x in exposures)
        end=max(x["claimed_ns"] for x in exposures)
        gap=max_gap_seconds*10**9
        # Select candidate controls using only pre-outcome fields: task ID,
        # claim fence and time; outcome availability is never a matching filter.
        claims=db.execute("""SELECT e.* FROM events e JOIN tasks t ON t.tenant=e.tenant
          AND t.task_id=json_extract(e.payload,'$.task_id')
          WHERE e.tenant=? AND e.kind='task.claim' AND t.crew=? AND e.at_ns BETWEEN ? AND ?
          AND NOT EXISTS(SELECT 1 FROM rsi_observations o WHERE o.tenant=e.tenant AND o.task_id=t.task_id)
          ORDER BY e.at_ns,e.seq LIMIT ?""",(p.tenant,rollout["crew"],max(0,start-gap),end+gap,MAX_CONTROL+1)).fetchall()
        if len(claims)>MAX_CONTROL:
            raise Conflict("control pool exceeds complete analysis bound")
        pool=defaultdict(list)
        seen=set()
        for claim in claims:
            event=json.loads(claim["payload"])
            tid=event["task_id"]
            # First attempt only, same as the existing scheduler candidate.
            if event["fence"]!=1 or tid in seen:
                continue
            seen.add(tid)
            task=db.execute("SELECT * FROM tasks WHERE tenant=? AND task_id=?",(p.tenant,tid)).fetchone()
            step=_plan_step(db,p,task)
            if step:
                pool[_stratum(step,task)].append((claim,task,event["fence"]))
        pairs=[]
        unmatched=[]
        for exposure in exposures:
            tid=exposure["task_id"]
            task=db.execute("SELECT * FROM tasks WHERE tenant=? AND task_id=?",(p.tenant,tid)).fetchone()
            if not task:
                raise IntegrityError("rollout task missing")
            step=_plan_step(db,p,task)
            if not step:
                unmatched.append({"task_id":tid,"reason":"committed_plan_unavailable"})
                continue
            stratum=_stratum(step,task)
            candidates=[record for record in pool[stratum] if abs(record[0]["at_ns"]-exposure["claimed_ns"])<=gap]
            if not candidates:
                unmatched.append({"task_id":tid,"reason":"no_overlapping_control"})
                continue
            claim,control,fence=min(candidates,key=lambda record:(abs(record[0]["at_ns"]-exposure["claimed_ns"]),
                                                                 record[0]["seq"]))
            pool[stratum].remove((claim,control,fence))
            pairs.append({"exposure":tid,"exposure_fence":exposure["fence"],"control":control["task_id"],
                          "control_fence":fence,"stratum":list(stratum),
                          "time_gap_ns":abs(claim["at_ns"]-exposure["claimed_ns"]),
                          "control_claim_digest":claim["digest"],
                          "exposure_outcome":_outcome(db,p,task,exposure["fence"]),
                          "control_outcome":_outcome(db,p,control,fence)})
        stats={metric:_bounds(pairs,len(exposures),metric) for metric in METRICS}
        return {"head":head,"rollout_id":rollout_id,"rollout_spec_digest":rollout["spec_hash"],
                "exposure_count":len(exposures),"matched":len(pairs),"unmatched":unmatched,"pairs":pairs,
                "metrics":stats,"evidence_digest":digest({"pairs":pairs,"unmatched":unmatched}),
                "disposition":"observational_only","causal_identification":False,
                "limitations":"Greedy unique nearest-time matching on coarse pre-outcome strata; unmeasured confounding and workload interference remain. Bounds concern missing matched outcomes only."}
