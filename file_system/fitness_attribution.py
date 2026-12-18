"""Workload-stratified architecture fitness on already registered cohorts.

Exact descriptive standardization controls only the recorded workload profile.
No causal identification, automated decisions or live treatment assignment.
"""
from collections import defaultdict
from fractions import Fraction
import json

from .fitness import _read,_window,METRICS
from .kernel import digest,integer
from .policy import require,identifier,Conflict,IntegrityError
from .projection import replay,verify

VERSION="fitness-workload-attribution-v1"
MAX_PROFILES=128


def _profile(state,tenant,attempt):
    task=state["tasks"].get((tenant,attempt["task_id"]))
    if not task:
        raise IntegrityError("attempt lacks historical task")
    payload=json.loads(task["payload"])
    deps=json.loads(task["dependencies"])
    if not isinstance(deps,list):
        raise IntegrityError("invalid historical dependencies")
    if not isinstance(payload,dict) or "plan_id" not in payload:
        # Ordinary tasks lack independently declared comparable economics.
        return None
    plan=state["plan_runs"].get((tenant,payload["plan_id"]))
    if not plan or plan["state"]!="committed":
        raise IntegrityError("planned task lacks committed plan")
    spec=json.loads(plan["spec"])
    if digest(spec)!=plan["spec_hash"]:
        raise IntegrityError("historical plan digest mismatch")
    steps=[x for x in spec["steps"] if x["task_id"]==attempt["task_id"]]
    if len(steps)!=1:
        raise IntegrityError("planned task step not unique")
    step=steps[0]
    expected={"objective":step["objective"],"evidence":step["evidence"],"risk":step["risk"],
              "plan_id":payload["plan_id"],"planned_units":step["units"]}
    if expected!=payload or step["crew"]!=task["crew"]:
        raise IntegrityError("historical task no longer matches plan")
    # Exact fixed design; no post hoc bin selection to manufacture an effect.
    return {"crew":task["crew"],"risk":step["risk"],"units":step["units"],"value":step["value"],
            "dependency_count":len(deps),"evidence_count":len(step["evidence"]),
            "first_attempt":attempt["fence"]==1}


def _stratify(state,tenant,window):
    groups=defaultdict(list)
    profiles={}
    unsupported=[]
    for attempt in window["attempts"]:
        profile=_profile(state,tenant,attempt)
        if profile is None:
            unsupported.append(attempt["claim_digest"])
            continue
        key=digest(profile)
        profiles[key]=profile
        groups[key].append(attempt)
    if len(groups)>MAX_PROFILES:
        raise Conflict("profile population exceeds complete analysis bound")
    return groups,profiles,unsupported


def _stats(attempts):
    complete=[a for a in attempts if a["review"] and a["finish"]]
    successes=sum(bool(a["finish"] and a["finish"]["state"]=="complete") for a in attempts)
    sums={k:sum(a["review"]["metrics"][k] for a in complete) for k in METRICS}
    sums["success_rate"]=successes*100
    incidents=sum(a["review"]["metrics"]["severity"]!="none" or a["review"]["metrics"]["governance"]<80
                  for a in complete)
    return {"claims":len(attempts),"complete":len(complete),"success":successes,"sums":sums,
            "incidents":incidents,"attempt_digest":digest(attempts)}


def _rational(x):
    return {"numerator":x.numerator,"denominator":x.denominator}


def _compare_groups(a,b,profiles,minimum,total_a,total_b):
    keys=sorted(set(a)|set(b))
    if len(keys)>MAX_PROFILES:
        raise Conflict("combined profile population exceeds complete analysis bound")
    rows=[]
    joint=[]
    common_a=common_b=0
    for key in keys:
        left=_stats(a.get(key,[]))
        right=_stats(b.get(key,[]))
        reasons=[]
        for name,stats in (("baseline",left),("candidate",right)):
            if stats["claims"]<minimum:
                reasons.append(name+"_insufficient")
            if stats["complete"]!=stats["claims"]:
                reasons.append(name+"_incomplete")
            if stats["incidents"]:
                reasons.append(name+"_governance_incident")
        differences={}
        if not reasons:
            differences={k:Fraction(right["sums"][k],right["claims"])-Fraction(left["sums"][k],left["claims"])
                         for k in (*METRICS,"success_rate")}
            # Pooled overlap reference weights, fixed by counts in both cohorts.
            weight=left["claims"]+right["claims"]
            joint.append((weight,differences))
            common_a+=left["claims"]
            common_b+=right["claims"]
        rows.append({"profile_digest":key,"profile":profiles[key],"baseline":left,"candidate":right,
                     "reasons":reasons,"differences":{k:_rational(v) for k,v in differences.items()}})
    weight_sum=sum(w for w,_ in joint)
    averages={k:_rational(sum((w*d[k] for w,d in joint),Fraction())/weight_sum)
              for k in (*METRICS,"success_rate")} if weight_sum else {}
    # Do not call a partially supported comparison a cohort-wide result.
    full=bool(joint) and common_a==total_a and common_b==total_b
    return {"profiles":rows,"overlap_profiles":len(joint),"baseline_common_claims":common_a,
            "candidate_common_claims":common_b,"baseline_unmatched_claims":total_a-common_a,
            "candidate_unmatched_claims":total_b-common_b,
            "standardized_differences":averages,
            "disposition":"complete_recorded_profile_overlap" if full else "partial_overlap" if joint else "abstain",
            "cohort_wide_comparison":full,"causal":False,"execution":False}


def analyze(kernel,p,study_id,*,min_per_profile=2):
    require(p,"admin","reviewer","orchestrator")
    identifier(study_id)
    integer(min_per_profile,2,128)
    with kernel.transaction(write=False) as db:
        kernel._verify_ledger(db,p.tenant)
        verify(db,p.tenant)
        row,spec,report=_read(db,p,study_id)
        if row["state"]!="evaluated" or not report:
            raise Conflict("evaluated fitness study required")
        baseline=spec["baseline"]
        candidate=report["candidate"]
        before=_window(db,p,spec["crew"],baseline["start_ns"],baseline["end_ns"],baseline["cursor"])
        after=_window(db,p,spec["crew"],candidate["start_ns"],candidate["end_ns"],candidate["cursor"],
                      after=baseline["cursor"]["seq"])
        if digest(before)!=spec["baseline_digest"] or digest(after)!=report["candidate_digest"]:
            raise IntegrityError("study cohort reconstruction mismatch")
        state_a=replay(db,p.tenant,through=baseline["cursor"]["seq"])
        state_b=replay(db,p.tenant,through=candidate["cursor"]["seq"])
        a,pa,ua=_stratify(state_a,p.tenant,before)
        b,pb,ub=_stratify(state_b,p.tenant,after)
        result=_compare_groups(a,b,{**pa,**pb},min_per_profile,before["claims"],after["claims"])
        return {"version":VERSION,"study_id":study_id,"report_digest":row["report_hash"],
                "min_per_profile":min_per_profile,"baseline_unsupported_claims":ua,
                "candidate_unsupported_claims":ub,**result,
                "limitations":"Observed standardization over recorded profile only; unmeasured workload, reviewers and personnel can differ. No causal attribution."}
