"""Offline retrieval qualification. No model-generated scores or hidden benchmarks."""
from dataclasses import dataclass
from .kernel import bounded_text,integer
from .policy import Invalid,require
from .hybrid import retrieve

@dataclass(frozen=True)
class Case:
    query: str
    relevant: tuple[str,...]
    forbidden: tuple[str,...]=()

    def __post_init__(self):
        bounded_text(self.query,4096)
        if not isinstance(self.relevant,tuple) or not isinstance(self.forbidden,tuple):
            raise Invalid("expected immutable case tuples")
        if set(self.relevant)&set(self.forbidden):
            raise Invalid("contradictory expected evidence")
        if len(set(self.relevant))!=len(self.relevant):
            raise Invalid("duplicate expected evidence")

def evaluate(kernel,p,cases,*,mode="hybrid",k=5):
    integer(k,1,100)
    if not cases or len(cases)>500:
        raise Invalid("evaluation must contain 1..500 labeled cases")
    totals={"recall":0.0,"reciprocal_rank":0.0,"precision":0.0,"leaks":0,"unexpected_nonempty":0}
    results=[]
    for case in cases:
        if not isinstance(case,Case):
            raise Invalid("invalid evaluation case")
        found=[item["path"] for item in retrieve(kernel,p,case.query,limit=k,mode=mode)["evidence"]]
        relevant=set(case.relevant)
        hits=set(found)&relevant
        leaks=len(set(found)&set(case.forbidden))
        rr=next((1/i for i,path in enumerate(found,1) if path in relevant),0)
        recall=len(hits)/len(relevant) if relevant else float(not found)
        precision=len(hits)/len(found) if found else float(not relevant)
        totals["recall"]+=recall
        totals["reciprocal_rank"]+=rr
        totals["precision"]+=precision
        totals["leaks"]+=leaks
        totals["unexpected_nonempty"]+=int(not relevant and bool(found))
        results.append({"query":case.query,"found":found,"recall":recall,"rr":rr,"precision":precision,"leaks":leaks})
    for metric in ("recall","reciprocal_rank","precision"):
        totals[metric]/=len(cases)
    from .kernel import digest
    return {"mode":mode,"k":k,"cases":len(cases),"metrics":totals,"results":results,
            "case_digest":digest([{"query":c.query,"relevant":c.relevant,"forbidden":c.forbidden} for c in cases])}

def qualify(baseline,candidate,*,minimum_recall=.8,maximum_regression=.02):
    if not 0<=minimum_recall<=1 or not 0<=maximum_regression<=1:
        raise Invalid("invalid acceptance thresholds")
    if baseline["case_digest"]!=candidate["case_digest"] or (baseline["cases"],baseline["k"])!=(candidate["cases"],candidate["k"]) or [
        row["query"] for row in baseline["results"]]!=[row["query"] for row in candidate["results"]]:
        raise Invalid("incomparable evaluation sets")
    b,c=baseline["metrics"],candidate["metrics"]
    violations=[]
    if c["leaks"]:
        violations.append("forbidden evidence")
    if c["unexpected_nonempty"]>b["unexpected_nonempty"]:
        violations.append("abstention regression")
    if c["recall"]<minimum_recall:
        violations.append("recall below floor")
    for name in ("recall","reciprocal_rank","precision"):
        if c[name]+maximum_regression<b[name]:
            violations.append(name+" regression")
    return {"accepted":not violations,"violations":violations,
            "delta":{k:c[k]-b[k] for k in c}}

def record_qualification(kernel,p,baseline,candidate,*,minimum_recall=.8,maximum_regression=.02):
    """Evidence only; qualification does not auto-modify production retrieval or policies."""
    from .kernel import digest
    require(p,"reviewer","admin")
    decision=qualify(baseline,candidate,minimum_recall=minimum_recall,maximum_regression=maximum_regression)
    with kernel.transaction() as db:
        kernel._event(db,p,"evaluation.qualification",{
            "baseline_digest":digest(baseline),"candidate_digest":digest(candidate),"decision":decision,
            "minimum_recall":minimum_recall,"maximum_regression":maximum_regression})
    return decision
