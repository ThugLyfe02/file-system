"""Precommitted multi-scenario challenge suite for bounded scheduler RSI.

The case is the unit of evidence. Repeated random worlds are not treated as
independent real-world observations. A failed suite cannot be resampled.
"""
import hashlib
import json
from .kernel import canonical,digest,integer,bounded_text
from .policy import require,identifier,Denied,Conflict,Invalid,IntegrityError
from .counterfactual import compare,gate,validate_scenario,VERSION

SUITE_VERSION="scheduler-challenge-v1"
FAMILIES=frozenset({"budget","deadline","dependency","shock","capacity","failure"})
MAX_AGE=7*86400*10**9

def structural_key(scenario):
    """Ignore cosmetic job names when rejecting duplicated challenges."""
    index={j["id"]:i for i,j in enumerate(scenario["jobs"])}
    jobs=[{k:v for k,v in j.items() if k not in {"id","depends"}}|
          {"depends":sorted(index[x] for x in j["depends"])} for j in scenario["jobs"]]
    return digest(scenario|{"jobs":jobs})

def _family(case):
    s=case["scenario"]
    jobs=s["jobs"]
    return {
        "budget":s["budget"]<sum(x["units"] for x in jobs),
        "deadline":any(x["deadline"] is not None for x in jobs),
        "dependency":any(x["depends"] for x in jobs),
        "shock":s["shock_ppm"]>0 and s["shock_multiplier"]>1,
        "capacity":any(sum(x["crew"]==c for x in jobs)>n for c,n in s["capacity"].items()),
        "failure":any(x["success_ppm"]<1_000_000 for x in jobs),
    }[case["family"]]

def validate_cases(cases,development):
    if not isinstance(cases,list) or not 6<=len(cases)<=18:
        raise Invalid("six to eighteen challenge scenarios required")
    keys={structural_key(development)}
    names=set()
    families=set()
    total_jobs=0
    for case in cases:
        if not isinstance(case,dict) or set(case)!={"id","family","scenario"}:
            raise Invalid("invalid challenge case")
        identifier(case["id"])
        if case["id"] in names or case["family"] not in FAMILIES:
            raise Invalid("duplicate case or unsupported family")
        validate_scenario(case["scenario"])
        if not _family(case):
            raise Invalid("case does not exercise declared stress family")
        key=structural_key(case["scenario"])
        if key in keys:
            raise Invalid("duplicate scenario structure or development scenario")
        keys.add(key)
        names.add(case["id"])
        families.add(case["family"])
        total_jobs+=len(case["scenario"]["jobs"])
    if families!=FAMILIES or total_jobs>384:
        raise Invalid("all six stress families and bounded total jobs required")

def evaluate_suite(spec,seed):
    integer(seed,0,2**63-1)
    records=[]
    for case in spec["cases"]:
        # Domain separated per-case random worlds, common to both policies.
        case_seed=int.from_bytes(hashlib.sha256(canonical([SUITE_VERSION,seed,case["id"],digest(case["scenario"])]).encode()).digest()[:8],"big")%(2**63)
        result=compare(case["scenario"],spec["baseline"],spec["candidate"],seed=case_seed,trials=spec["trials"])
        verdict=gate(result)
        harms=[v for v in verdict["violations"] if v!="no positive mean value"]
        delta=result["paired"]["mean_value_delta"]
        if delta<0:
            harms.append("negative mean value")
        records.append({"id":case["id"],"family":case["family"],"result":result,"harms":harms,
                        "win":delta>0 and not harms})
    wins=sum(r["win"] for r in records)
    violations=[{"id":r["id"],"harms":r["harms"]} for r in records if r["harms"]]
    if wins*3<len(records)*2:
        violations.append({"id":"suite","harms":["fewer than two thirds of cases improved"]})
    return {"version":SUITE_VERSION,"simulator":VERSION,"seed":seed,"case_count":len(records),
            "wins":wins,"cases":records,"violations":violations,"qualified":not violations,
            "limitations":"Precommitted synthetic stress matrix, no inference of real-world causality or reliability."}

def _read(db,p,qid):
    row=db.execute("SELECT * FROM qualification_runs WHERE tenant=? AND qualification_id=?",(p.tenant,qid)).fetchone()
    if not row:
        raise Denied("qualification unavailable")
    spec=json.loads(row["spec"])
    report=json.loads(row["report"]) if row["report"] else None
    if digest(spec)!=row["spec_hash"] or (report is not None and digest(report)!=row["report_hash"]):
        raise IntegrityError("qualification evidence mismatch")
    return row,spec,report

def _experiment(db,p,experiment_id):
    from .rsi import _experiment
    return _experiment(db,p,experiment_id)

def release_evidence(kernel,db,p,experiment_id,qid):
    strict=db.execute("SELECT 1 FROM tenant_enforcement WHERE tenant=?",(p.tenant,)).fetchone()
    if qid is None:
        if strict:
            raise Conflict("strict tenant requires multi-scenario qualification")
        return None
    identifier(qid)
    row,spec,report=_read(db,p,qid)
    exp,_,_=_experiment(db,p,experiment_id)
    if row["state"]!="qualified" or not report or not report["qualified"] or row["experiment_id"]!=experiment_id:
        raise Conflict("matching qualified suite required")
    if spec["experiment_hash"]!=exp["spec_hash"] or spec["experiment_report"]!=exp["report_hash"] or spec["version"]!=SUITE_VERSION or report["simulator"]!=VERSION:
        raise IntegrityError("suite not bound to current experiment")
    if p.subject in {row["author"],row["reviewer"]}:
        raise Denied("independent release authority required")
    if not 0<=kernel.clock()-row["created_ns"]<=MAX_AGE:
        raise Conflict("qualification expired")
    return {"id":qid,"spec_digest":row["spec_hash"],"report_digest":row["report_hash"]}

class Qualification:
    def __init__(self,kernel):
        self.kernel=kernel

    def register(self,p,qualification_id,experiment_id,cases,*,trials=64):
        require(p,"admin","reviewer")
        identifier(qualification_id)
        identifier(experiment_id)
        integer(trials,32,128)
        cases=json.loads(canonical(cases))
        with self.kernel.transaction() as db:
            exp,dev,_=_experiment(db,p,experiment_id)
            if p.subject in {exp["author"],exp["reviewer"]}:
                raise Denied("independent challenge curator required")
            validate_cases(cases,dev["scenario"])
            if db.execute("SELECT 1 FROM qualification_runs WHERE tenant=? AND (qualification_id=? OR experiment_id=?)",
                          (p.tenant,qualification_id,experiment_id)).fetchone():
                raise Conflict("only one precommitted suite per experiment")
            spec={"version":SUITE_VERSION,"simulator":VERSION,"experiment_hash":exp["spec_hash"],
                  "experiment_report":exp["report_hash"],"baseline":dev["baseline"],"candidate":dev["candidate"],
                  "trials":trials,"cases":cases}
            checksum=digest(spec)
            db.execute("INSERT INTO qualification_runs VALUES(?,?,?,?,?,?,'registered',NULL,NULL,NULL,?)",
                       (p.tenant,qualification_id,experiment_id,p.subject,canonical(spec),checksum,self.kernel.clock()))
            self.kernel._event(db,p,"qualification.register",{"id":qualification_id,"experiment":experiment_id,"digest":checksum})
        return {"state":"registered","digest":checksum}

    def evaluate(self,p,qualification_id,*,spec_hash,seed,reason):
        require(p,"admin","reviewer")
        identifier(qualification_id)
        bounded_text(reason,1024)
        with self.kernel.transaction(write=False) as db:
            row,spec,_=_read(db,p,qualification_id)
            exp,dev,original_report=_experiment(db,p,row["experiment_id"])
            if p.subject in {row["author"],exp["author"],exp["reviewer"]}:
                raise Denied("independent challenge evaluator required")
            if row["state"]!="registered" or row["spec_hash"]!=spec_hash:
                raise Conflict("qualification specification mismatch or consumed")
            if not 0<=self.kernel.clock()-row["created_ns"]<=MAX_AGE:
                raise Conflict("qualification expired")
            if seed in {dev["seed"],original_report["holdout"]["seed"]}:
                raise Conflict("independent seed required")
        report=evaluate_suite(spec,seed)|{"reason":reason}
        checksum=digest(report)
        state="qualified" if report["qualified"] else "rejected"
        with self.kernel.transaction() as db:
            current,_,_=_read(db,p,qualification_id)
            if current["state"]!="registered" or current["spec_hash"]!=spec_hash:
                raise Conflict("qualification concurrently consumed")
            if not 0<=self.kernel.clock()-current["created_ns"]<=MAX_AGE:
                raise Conflict("qualification expired during evaluation")
            db.execute("UPDATE qualification_runs SET state=?,reviewer=?,report=?,report_hash=? WHERE tenant=? AND qualification_id=?",
                       (state,p.subject,canonical(report),checksum,p.tenant,qualification_id))
            self.kernel._event(db,p,"qualification.evaluate",{"id":qualification_id,"state":state,"digest":checksum})
        return {"state":state,"report_digest":checksum,"report":report}

    def status(self,p,qualification_id):
        require(p,"admin","reviewer","orchestrator")
        identifier(qualification_id)
        with self.kernel.transaction(write=False) as db:
            row,spec,report=_read(db,p,qualification_id)
            return {"state":row["state"],"spec":spec,"digest":row["spec_hash"],"report":report,"report_digest":row["report_hash"]}
