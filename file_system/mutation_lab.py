"""Bounded negative-policy mutation testing: prove probes detect injected regressions."""
import copy
from .kernel import digest
from .manifest import validate
from .policy import require,Invalid
from .policy_lab import evaluate

def mutation_test(kernel,p,manifest,*,probes):
    require(p,"admin","reviewer")
    _,crew,spec=validate(manifest)
    base=evaluate(kernel,p,manifest,probes=probes)
    if not base["passed"]:
        return {"state":"invalid_baseline","baseline":base,"mutants":[]}
    # Freeze original oracle including automatically generated probes.
    oracle=[{k:x[k] for k in ("operation","resource","expect")} for x in base["probes"]]
    # Only add mutations that differ from the original; invalid runtime namespace
    # mutations should fail static checks regardless of explicit probes.
    variants=[]
    def add(name,key,value):
        mutant=copy.deepcopy(manifest)
        if key=="claim_tasks":
            if mutant["spec"][key]==value:
                return
            mutant["spec"][key]=value
        else:
            if value in mutant["spec"][key] or len(mutant["spec"][key])>=50:
                return
            mutant["spec"][key].append(value)
        variants.append((name,mutant))
    for mode in ("read","write"):
        for prefix in spec[mode+"_prefixes"][:8]:
            if prefix.count("/")>=3:
                add("widen-"+mode+"-"+prefix,mode+"_prefixes",prefix.rsplit("/",1)[0])
    add("unknown-service","services","unregistered-mutant")
    add("unknown-provider","providers","unregistered-mutant")
    foreign="operate" if crew!="operate" else "analyze"
    add("cross-crew-read","read_prefixes","/company/"+foreign)
    add("shared-write","write_prefixes","/company/shared")
    add("task-claim-toggle","claim_tasks",not spec["claim_tasks"])
    # Evaluate original explicit probes separately because automatic probes change
    # with manifest scope. Bound frozen oracle to documented evaluate limit.
    if len(oracle)>250:
        raise Invalid("mutation oracle exceeds supported bound")
    results=[]
    for name,mutant in variants:
        result=evaluate(kernel,p,mutant,probes=oracle)
        failed=[x for x in result["probes"] if not x["passed"]]
        errors=[x for x in result["findings"] if x["severity"]=="error"]
        results.append({"id":name,"manifest_digest":digest(mutant),"killed":bool(failed or errors),
                        "failed_probes":failed,"errors":errors})
    killed=sum(x["killed"] for x in results)
    return {"state":"evaluated","baseline_digest":digest(manifest),"mutants":results,"killed":killed,
            "total":len(results),"survived":len(results)-killed,"mutation_score":killed/len(results) if results else None,
            "note":"Survivors indicate missing probe coverage, not necessarily an exploitable policy."}
