"""Cross-generation RSI persistence over common recorded workload profiles.

Compare each generation's sealed promoted outcomes to its own pinned baseline
using one common-support weighting across generations. Never multiply
observational gains or claim a causal long-term improvement.
"""
from collections import defaultdict
from fractions import Fraction
import json

from .kernel import digest, integer
from .policy import require, CREWS, Invalid, Conflict, IntegrityError
from .projection import verify,replay
from .lineage import _terminal,METRICS
from .fitness_attribution import _profile,_rational

VERSION="generation-persistence-v1"
MAX_GENERATIONS=8
MAX_PROFILES=128


def _cohort(state,p,samples,*,baseline):
    groups=defaultdict(list)
    profiles={}
    unsupported=0
    for sample in samples:
        profile=_profile(state,p.tenant,sample)
        if profile is None:
            unsupported+=1
            continue
        key=digest(profile)
        profiles[key]=profile
        metrics=sample["metrics"]
        if baseline:
            review=state["task_reviews"].get((p.tenant,sample["task_id"],sample["fence"]))
            if not review or json.loads(review["metrics"])!=metrics:
                raise IntegrityError("baseline review evidence differs")
        groups[key].append(metrics)
    if len(groups)>MAX_PROFILES:
        raise Conflict("profile population exceeds complete analysis bound")
    return groups,profiles,unsupported


def _supported(rows,minimum):
    return (len(rows)>=minimum and all(m is not None and m["severity"]=="none" and
            m["governance"]>=80 for m in rows))


def _delta(a,b):
    return {k:Fraction(sum(m[k] for m in b),len(b))-Fraction(sum(m[k] for m in a),len(a)) for k in METRICS}


def _compare(generations,minimum):
    if not generations:
        return {"disposition":"abstain","common_profiles":[],"generations":[],"reason":"no_terminal_generations"}
    sets=[]
    all_profiles={}
    for gen in generations:
        all_profiles.update(gen["profiles"])
        sets.append({key for key in gen["baseline"] if _supported(gen["baseline"][key],minimum)
                     and _supported(gen["promoted"].get(key,[]),minimum)})
    common=set.intersection(*sets)
    if len(all_profiles)>MAX_PROFILES:
        raise Conflict("combined workload profile bound exceeded")
    # Common reference weights pooled over all baseline and promoted counts.
    weights={key:sum(len(g["baseline"][key])+len(g["promoted"][key]) for g in generations)
             for key in common}
    weight_sum=sum(weights.values())
    output=[]
    for gen in generations:
        nbase=sum(len(gen["baseline"][k]) for k in common)
        nprom=sum(len(gen["promoted"][k]) for k in common)
        means={}
        if weight_sum:
            deltas={k:_delta(gen["baseline"][k],gen["promoted"][k]) for k in sorted(common)}
            means={name:sum((weights[k]*deltas[k][name] for k in sorted(common)),Fraction())/weight_sum for name in METRICS}
        full=bool(common) and nbase==gen["baseline_count"] and nprom==gen["promoted_count"]
        positive=bool(means) and all(v>=0 for v in means.values()) and any(v>0 for v in means.values())
        output.append({"generation":gen["generation"],"rollout_id":gen["rollout_id"],"state":gen["state"],
                       "terminal_digest":gen["terminal_digest"],"baseline_count":gen["baseline_count"],
                       "promoted_count":gen["promoted_count"],"baseline_common":nbase,"promoted_common":nprom,
                       "full_support":full,"standardized_delta":{k:_rational(v) for k,v in means.items()},
                       "positive_no_regression":positive})
    consecutive=all(b["generation"]==a["generation"]+1 for a,b in zip(output,output[1:]))
    complete=len(output)>=3 and consecutive and all(g["state"]=="completed" and g["full_support"] for g in output)
    if not common:
        disposition="abstain"
    elif not complete:
        disposition="partial_or_incomplete_generation_evidence"
    elif all(g["positive_no_regression"] for g in output):
        disposition="repeated_observed_positive_deltas"
    else:
        disposition="no_consistent_positive_deltas"
    return {"disposition":disposition,"common_profiles":[{"profile_digest":k,"profile":all_profiles[k],"weight":weights[k]}
                for k in sorted(common)],"generations":output,"complete_generation_support":complete}


def analyze(kernel,p,crew,*,generations=3,min_per_profile=2):
    require(p,"admin","reviewer","orchestrator")
    if crew not in CREWS:
        raise Invalid("invalid crew")
    integer(generations,3,MAX_GENERATIONS)
    integer(min_per_profile,2,64)
    with kernel.transaction(write=False) as db:
        head=kernel._verify_ledger(db,p.tenant)
        verify(db,p.tenant)
        rows=db.execute("SELECT * FROM rsi_rollouts WHERE tenant=? AND crew=? ORDER BY generation DESC LIMIT ?",
                        (p.tenant,crew,generations)).fetchall()
        cohorts=[]
        pending=[]
        for row in reversed(rows):
            if row["state"] not in {"completed","rolled_back"}:
                pending.append(row["generation"])
                continue
            terminal=_terminal(db,p,row)
            state=replay(db,p.tenant,through=terminal["cursor"]["seq"])
            baseline=terminal["baseline"]["observations"]
            promoted=[o for o in terminal["observations"] if o["stage"]=="promoted"]
            left,lp,_=_cohort(state,p,baseline,baseline=True)
            right,rp,_=_cohort(state,p,promoted,baseline=False)
            cohorts.append({"generation":row["generation"],"rollout_id":row["rollout_id"],"state":row["state"],
                            "terminal_digest":digest(terminal),"baseline_count":len(baseline),
                            "promoted_count":len(promoted),"baseline":left,"promoted":right,"profiles":{**lp,**rp}})
        result=_compare(cohorts,min_per_profile)
        if len(cohorts)!=generations or pending:
            result["complete_generation_support"]=False
            if result["disposition"]!="abstain":
                result["disposition"]="partial_or_incomplete_generation_evidence"
        return {"version":VERSION,"head":head,"crew":crew,"requested_generations":generations,
                "pending_generations":pending,"min_per_profile":min_per_profile,**result,
                "causal":False,"execution":False,
                "limitations":"Common-profile observational relative deltas; different baselines and unmeasured factors remain. Not cumulative ROI or causal persistence."}
