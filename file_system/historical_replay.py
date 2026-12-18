"""Bounded scheduler replay on fully observed historical planned workloads.

The clock durations and terminal outcomes are fixed recorded inputs, not
assumed policy-invariant truths. No task claims or live tool actions occur.
"""
import json

from .kernel import digest,integer
from .policy import require,identifier,Invalid,Conflict,IntegrityError
from .projection import verify,replay
from .fitness import _read,_window,NS
from .fitness_attribution import _profile
from .counterfactual import _trial,validate_scenario

VERSION="historical-replay-v1"
MAX_TASKS=64
REPLAY_POLICIES=("fifo","density")


def _topological(jobs):
    children={key:[] for key in jobs}
    degree={}
    for key,job in jobs.items():
        degree[key]=len(job["depends"])
        for parent in job["depends"]:
            children[parent].append(key)
    # FIFO order is recorded first-claim order, restricted by dependencies.
    pending=sorted((key for key in jobs if degree[key]==0),key=lambda k:jobs[k]["ordinal"])
    ordered=[]
    while pending:
        key=pending.pop(0)
        ordered.append(key)
        for child in children[key]:
            degree[child]-=1
            if degree[child]==0:
                pending.append(child)
        pending.sort(key=lambda k:jobs[k]["ordinal"])
    if len(ordered)!=len(jobs):
        raise IntegrityError("historical dependency cycle")
    return ordered


def analyze(kernel,p,study_id,*,cohort="candidate",capacity_slots=1,budget=None,baseline="fifo",candidate="density"):
    require(p,"admin","reviewer","orchestrator")
    identifier(study_id)
    integer(capacity_slots,1,16)
    if budget is not None:
        integer(budget,0,10**9)
    if cohort not in {"baseline","candidate"} or baseline not in REPLAY_POLICIES or candidate not in REPLAY_POLICIES or baseline==candidate:
        raise Invalid("invalid replay comparison")
    with kernel.transaction(write=False) as db:
        kernel._verify_ledger(db,p.tenant)
        verify(db,p.tenant)
        row,spec,report=_read(db,p,study_id)
        if row["state"]!="evaluated" or not report:
            raise Conflict("evaluated study required")
        window=spec["baseline"] if cohort=="baseline" else report["candidate"]
        checksum=spec["baseline_digest"] if cohort=="baseline" else report["candidate_digest"]
        observed=_window(db,p,spec["crew"],window["start_ns"],window["end_ns"],window["cursor"],
                         after=spec["baseline"]["cursor"]["seq"] if cohort=="candidate" else 0)
        if digest(observed)!=checksum:
            raise IntegrityError("historical cohort reconstruction mismatch")
        if len(observed["attempts"])>MAX_TASKS:
            raise Conflict("replay exceeds complete task bound")
        state=replay(db,p.tenant,through=window["cursor"]["seq"])
        ids={a["task_id"] for a in observed["attempts"]}
        gaps=[]
        if len(ids)!=len(observed["attempts"]):
            gaps.append({"reason":"multiple_attempts_for_task"})
        jobs={}
        draws={}
        external=set()
        for ordinal,attempt in enumerate(observed["attempts"]):
            tid=attempt["task_id"]
            profile=_profile(state,p.tenant,attempt)
            if not profile or not profile["first_attempt"] or not attempt["finish"] or not attempt["review"]:
                gaps.append({"task_id":tid,"reason":"unsupported_or_incomplete_attempt"})
                continue
            elapsed=attempt["finish"]["at_ns"]-attempt["claim_ns"]
            duration=max(1,(elapsed+NS-1)//NS)
            if elapsed<0 or duration>100000:
                gaps.append({"task_id":tid,"reason":"duration_outside_model_bound"})
                continue
            task=state["tasks"][(p.tenant,tid)]
            dependencies=json.loads(task["dependencies"])
            internal=[]
            for parent in dependencies:
                if parent in ids:
                    internal.append(parent)
                    continue
                matches=db.execute("""SELECT digest FROM events WHERE tenant=? AND kind='task.finish'
                    AND seq<=? AND at_ns<? AND json_extract(payload,'$.task_id')=?
                    AND json_extract(payload,'$.state')='complete' ORDER BY seq LIMIT 2""",
                    (p.tenant,window["cursor"]["seq"],window["start_ns"],parent)).fetchall()
                if len(matches)!=1:
                    gaps.append({"task_id":tid,"reason":"external_dependency_not_complete_before_window"})
                else:
                    external.add(matches[0]["digest"])
            jobs[tid]={"id":tid,"crew":profile["crew"],"duration":duration,"jitter":0,
                       "units":profile["units"],"value":profile["value"],"deadline":None,
                       "depends":internal,"success_ppm":1000000 if attempt["finish"]["state"]=="complete" else 0,
                       "ordinal":ordinal}
            draws[tid]=(duration,attempt["finish"]["state"]=="complete")
        if not jobs:
            gaps.append({"reason":"empty_supported_workload"})
        base={"version":VERSION,"study_id":study_id,"cohort":cohort,"pinned_cohort_digest":checksum,
              "claims":len(observed["attempts"]),"gaps":gaps,"external_dependency_digests":sorted(external),
              "execution":False,"causal":False}
        if gaps:
            return {**base,"disposition":"abstain"}
        order=_topological(jobs)
        scenario={"jobs":[{k:v for k,v in jobs[tid].items() if k!="ordinal"} for tid in order],
                  "capacity":{spec["crew"]:capacity_slots},"budget":sum(j["units"] for j in jobs.values()) if budget is None else budget,
                  "shock_ppm":0,"shock_multiplier":1}
        validate_scenario(scenario)
        a=_trial(scenario,draws,baseline,trace=True)
        b=_trial(scenario,draws,candidate,trace=True)
        return {**base,"disposition":"fixed_historical_outcome_replay","scenario_digest":digest(scenario),
                "fixed_draws_digest":digest(draws),"baseline":{"policy":baseline,**a},"candidate":{"policy":candidate,**b},
                "deltas":{k:b[k]-a[k] for k in ("value","spent","elapsed","successful","failed","blocked","unstarted")},
                "limitations":"Fixed observed duration rounded up to seconds and outcome, all jobs available initially, hypothetical supplied capacity/budget, no deadline data. Alternative policies may change outcomes in production."}
