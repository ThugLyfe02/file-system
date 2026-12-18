"""Paired, deterministic stress experiments. Never dispatches or modifies live state."""
from collections import Counter
from fractions import Fraction
import hashlib
import math
from .kernel import digest, integer
from .policy import Invalid, identifier, CREWS

POLICIES = ("fifo", "density", "deadline", "risk-adjusted")
VERSION = "paired-dag-v1"
PPM = 1_000_000

def validate_scenario(scenario):
    if not isinstance(scenario,dict) or set(scenario)!={"jobs","capacity","budget","shock_ppm","shock_multiplier"}:
        raise Invalid("invalid scenario envelope")
    jobs=scenario["jobs"]
    capacity=scenario["capacity"]
    if not isinstance(jobs,list) or not 1<=len(jobs)<=64:
        raise Invalid("1..64 jobs required")
    if not isinstance(capacity,dict) or not capacity or set(capacity)-CREWS:
        raise Invalid("invalid crew capacity")
    for value in capacity.values():
        integer(value,1,16)
    integer(scenario["budget"],0,10**9)
    integer(scenario["shock_ppm"],0,PPM)
    integer(scenario["shock_multiplier"],1,8)
    known=set()
    for job in jobs:
        if not isinstance(job,dict) or set(job)!={"id","crew","duration","jitter","units","value","success_ppm","deadline","depends"}:
            raise Invalid("invalid job shape")
        identifier(job["id"])
        if job["id"] in known or job["crew"] not in capacity:
            raise Invalid("duplicate job or crew not provisioned")
        for k in ("duration","units"):
            integer(job[k],1,100000)
        integer(job["jitter"],0,job["duration"]-1)
        integer(job["value"],0,100000)
        integer(job["success_ppm"],0,PPM)
        if job["deadline"] is not None:
            integer(job["deadline"],1,10**8)
        deps=job["depends"]
        if not isinstance(deps,list) or any(not isinstance(d,str) for d in deps) or len(deps)!=len(set(deps)) or set(deps)-known:
            raise Invalid("dependencies must be unique, earlier jobs")
        known.add(job["id"])
    return scenario

def random_below(seed,trial,key,stream,limit):
    # Stateless domain-separated draws guarantee same exogenous world across policies.
    body=f"{VERSION}:{seed}:{trial}:{key}:{stream}".encode()
    return int.from_bytes(hashlib.sha256(body).digest()[:16],"big")%limit

def world(scenario,seed,trial):
    shock=random_below(seed,trial,"global","shock",PPM)<scenario["shock_ppm"]
    draws={}
    for job in scenario["jobs"]:
        jid=job["id"]
        duration=job["duration"]+random_below(seed,trial,jid,"duration",2*job["jitter"]+1)-job["jitter"]
        if shock:
            duration*=scenario["shock_multiplier"]
        draws[jid]=(duration,random_below(seed,trial,jid,"success",PPM)<job["success_ppm"])
    return draws,shock

def _trial(scenario,draws,policy,*,trace=False):
    if policy not in POLICIES:
        raise Invalid("unknown scheduling policy")
    pending=list(scenario["jobs"])
    order={j["id"]:i for i,j in enumerate(pending)}
    capacity=scenario["capacity"]
    budget=scenario["budget"]
    spent=0
    now=0
    running=[]
    success=set()
    failed=set()
    blocked=set()
    earned=0
    late=0
    started=0
    events=[]
    def event(kind,job,**extra):
        if trace:
            events.append({"at":now,"id":job["id"],"event":kind,**extra})
    def rank(job):
        if policy=="density":
            return (-Fraction(job["value"],job["units"]),order[job["id"]])
        if policy=="deadline":
            return (job["deadline"] if job["deadline"] is not None else 10**12,order[job["id"]])
        if policy=="risk-adjusted":
            return (-Fraction(job["value"]*job["success_ppm"],job["units"]*(job["duration"]+job["jitter"])),order[job["id"]])
        return (order[job["id"]],)
    while pending or running:
        finishing=[x for x in running if x[0]==now]
        running=[x for x in running if x[0]!=now]
        for _,job in finishing:
            jid=job["id"]
            if draws[jid][1]:
                success.add(jid)
                if job["deadline"] is None or now<=job["deadline"]:
                    earned+=job["value"]
                else:
                    late+=1
                event("success",job)
            else:
                failed.add(jid)
                event("failure",job)
        # Topological input permits one sweep to propagate dependency failures.
        for job in pending[:]:
            if set(job["depends"]) & (failed|blocked):
                blocked.add(job["id"])
                pending.remove(job)
                event("dependency-block",job)
        used=Counter(job["crew"] for _,job in running)
        eligible=sorted((j for j in pending if set(j["depends"])<=success),key=rank)
        for job in eligible:
            if spent+job["units"]>budget or used[job["crew"]]>=capacity[job["crew"]]:
                continue
            pending.remove(job)
            spent+=job["units"]
            started+=1
            used[job["crew"]]+=1
            running.append((now+draws[job["id"]][0],job))
            event("start",job,units=job["units"])
        if not running:
            break
        now=min(x[0] for x in running)
    return {"value":earned,"spent":spent,"elapsed":now,"successful":len(success),"failed":len(failed),
            "late":late,"blocked":len(blocked),"unstarted":len(pending),"started":started,
            **({"trace":events} if trace else {})}

def simulate(scenario,policy,*,seed,trial=0):
    validate_scenario(scenario)
    integer(seed,0,2**63-1)
    integer(trial,0,100000)
    draws,shock=world(scenario,seed,trial)
    return _trial(scenario,draws,policy,trace=True)|{"shock":shock,"world_digest":digest(draws)}

def _tail(values):
    # Conservative empirical worst decile, not a calibrated probability statement.
    return sum(sorted(values)[:max(1,math.ceil(len(values)/10))])/max(1,math.ceil(len(values)/10))

def _summary(rows):
    count=len(rows)
    return {k:round(sum(x[k] for x in rows)/count,6) for k in ("value","spent","elapsed","successful","failed","late","blocked","unstarted")} | {
        "value_worst_decile":round(_tail([x["value"] for x in rows]),6),
        "max_spent":max(x["spent"] for x in rows),
        "max_elapsed":max(x["elapsed"] for x in rows),
        "trials":count,
    }

def compare(scenario,baseline,candidate,*,seed,trials=128):
    validate_scenario(scenario)
    integer(seed,0,2**63-1)
    integer(trials,32,512)
    if baseline not in POLICIES or candidate not in POLICIES or baseline==candidate:
        raise Invalid("two distinct supported policies required")
    a,b=[],[]
    shocks=0
    for i in range(trials):
        draws,shock=world(scenario,seed,i)
        shocks+=shock
        a.append(_trial(scenario,draws,baseline))
        b.append(_trial(scenario,draws,candidate))
    differences=[y["value"]-x["value"] for x,y in zip(a,b)]
    return {"version":VERSION,"scenario_digest":digest(scenario),"seed":seed,"trials":trials,
            "baseline":baseline,"candidate":candidate,"baseline_metrics":_summary(a),"candidate_metrics":_summary(b),
            "paired":{"mean_value_delta":round(sum(differences)/trials,6),
                      "worst_decile_delta":round(_tail(differences),6),
                      "wins":sum(d>0 for d in differences),"losses":sum(d<0 for d in differences),
                      "ties":sum(d==0 for d in differences),"worst_delta":min(differences)},
            "shocks":shocks,"result_digest":digest({"baseline":a,"candidate":b}),
            "limitations":"Synthetic paired stress worlds; no real-world causal or performance claim."}

def gate(result):
    a,b=result["baseline_metrics"],result["candidate_metrics"]
    paired=result["paired"]
    violations=[]
    if paired["mean_value_delta"]<=0:
        violations.append("no positive mean value")
    if paired["worst_decile_delta"]<0:
        violations.append("paired downside regression")
    if b["value_worst_decile"]<a["value_worst_decile"]:
        violations.append("absolute downside regression")
    if b["spent"]>a["spent"]:
        violations.append("mean cost regression")
    if b["late"]>a["late"]:
        violations.append("deadline regression")
    if b["failed"]>a["failed"]:
        violations.append("failure regression")
    return {"qualified":not violations,"violations":violations,"method":"non-inferiority-plus-positive-value-v1"}
