"""Non-effectful manifest policy diff, explicit adversarial probes and registry checks."""
import json
from .kernel import digest,integer
from .manifest import validate,latest,scope
from .policy import require,identifier,canonical_path,authorize,Principal,Denied,Invalid,IntegrityError
from .gateway import local_services
from types import SimpleNamespace

def _services():
    from .outbox import SERVICE,CREWS
    return {s.name:s for s in local_services()} | {SERVICE:SimpleNamespace(crews=CREWS)}

from .inference import InferenceBroker

def _prefix(value,prefix):
    return value==prefix or value.startswith(prefix+"/")

def _decision(identity,spec,operation,resource,services,providers):
    try:
        if operation in {"read","write"}:
            authorize(identity,resource,operation)
            return any(_prefix(resource,p) for p in spec[operation+"_prefixes"])
        if operation=="service":
            return resource in spec["services"] and resource in services and identity.crew in services[resource].crews
        if operation=="provider":
            return resource in spec["providers"] and resource in providers and providers[resource].local and identity.crew in providers[resource].crews
        if operation=="task":
            return spec["claim_tasks"]
    except Denied:
        return False
    raise Invalid("unknown policy probe")

def evaluate(kernel,p,manifest,*,probes):
    require(p,"admin","reviewer")
    subject,crew,spec=validate(manifest)
    identity=Principal(p.tenant,subject,"agent",crew)
    if not isinstance(probes,list) or len(probes)>250:
        raise Invalid("up to 250 explicit probes")
    services=_services()
    providers=InferenceBroker(kernel).providers
    findings=[]
    for mode in ("read","write"):
        for path in spec[mode+"_prefixes"]:
            try:
                authorize(identity,path,mode)
            except Denied:
                findings.append({"severity":"error","code":"namespace-denied","operation":mode,"resource":path})
            if any(other!=path and _prefix(path,other) for other in spec[mode+"_prefixes"]):
                findings.append({"severity":"warning","code":"redundant-prefix","operation":mode,"resource":path})
    for operation,registry in (("service",services),("provider",providers)):
        for resource in spec[operation+"s"]:
            if not _decision(identity,spec,operation,resource,services,providers):
                findings.append({"severity":"error","code":"registry-or-crew-denied","operation":operation,"resource":resource})
    with kernel.transaction(write=False) as db:
        old=latest(db,p.tenant,subject)
        previous=None
        if old:
            previous=json.loads(old["manifest"])
            if digest(previous)!=old["manifest_hash"]:
                raise IntegrityError("manifest digest mismatch")
            validate(previous)
        live=bool(old and old["state"]=="active")
        diff={"added":{},"removed":{},"crew_changed":bool(previous and previous["crew"]!=crew)}
        empty={"read_prefixes":[],"write_prefixes":[],"services":[],"providers":[],"claim_tasks":False}
        before=previous["spec"] if previous else empty
        for key in ("read_prefixes","write_prefixes"):
            diff["added"][key]=sorted(x for x in spec[key] if not any(_prefix(x,y) for y in before[key]))
            diff["removed"][key]=sorted(x for x in before[key] if not any(_prefix(x,y) for y in spec[key]))
        for key in ("services","providers"):
            diff["added"][key]=sorted(set(spec[key])-set(before[key]))
            diff["removed"][key]=sorted(set(before[key])-set(spec[key]))
        diff["added"]["claim_tasks"]=spec["claim_tasks"] and not before["claim_tasks"]
        diff["removed"]["claim_tasks"]=before["claim_tasks"] and not spec["claim_tasks"]
        # Generate segment boundary and namespace negative probes automatically.
        automatic=[]
        other="analyze" if crew!="analyze" else "operate"
        foreign="foreign" if p.tenant!="foreign" else "other-tenant"
        for mode in ("read","write"):
            for prefix in spec[mode+"_prefixes"]:
                sibling=prefix+"-sibling"
                try:
                    canonical_path(sibling)
                except Invalid:
                    continue
                if not any(_prefix(sibling,x) for x in spec[mode+"_prefixes"]):
                    automatic.append({"operation":mode,"resource":sibling,"expect":False})
            automatic.extend({"operation":mode,"resource":x,"expect":False} for x in
                             ["/company/"+other+"/probe","/customers/"+foreign+"/probe","/personal/foreign/probe","/audit/system"])
        for service in services:
            if service not in spec["services"]:
                automatic.append({"operation":"service","resource":service,"expect":False})
        results=[]
        for probe in probes+automatic:
            if not isinstance(probe,dict) or set(probe)!={"operation","resource","expect"} or type(probe["expect"]) is not bool:
                raise Invalid("invalid policy probe")
            op,res=probe["operation"],probe["resource"]
            if op in {"read","write"}:
                canonical_path(res)
            elif op in {"service","provider"}:
                identifier(res)
            elif op=="task" and res is None:
                pass
            else:
                raise Invalid("invalid operation/resource")
            actual=_decision(identity,spec,op,res,services,providers)
            results.append(probe|{"actual":actual,"passed":actual==probe["expect"]})
        return {"manifest_digest":digest(manifest),"live_version":old["version"] if old else None,
                "currently_active":live,"changes":diff,"findings":findings,"probes":results,
                "passed":not any(f["severity"]=="error" for f in findings) and all(x["passed"] for x in results),
                "note":"Static and explicit probe checks only; no authority granted or manifest changed."}

def effective(kernel,p,subject,*,operation,resource=None):
    """Dry-run actual current identity and scope. Does not check budget/lease/approval."""
    require(p,"admin","reviewer")
    identifier(subject)
    with kernel.transaction(write=False) as db:
        row=latest(db,p.tenant,subject)
        if not row:
            return {"allowed":False,"reason":"manifest absent"}
        manifest=json.loads(row["manifest"])
        if digest(manifest)!=row["manifest_hash"]:
            raise IntegrityError("manifest digest mismatch")
        _,crew,spec=validate(manifest)
        identity=Principal(p.tenant,subject,"agent",crew)
        if operation in {"read","write"}:
            canonical_path(resource)
        elif operation in {"service","provider"}:
            identifier(resource)
        elif operation!="task" or resource is not None:
            raise Invalid("invalid operation")
        try:
            scope(kernel,db,identity,operation,resource)
            services=_services()
            providers=InferenceBroker(kernel).providers
            if not _decision(identity,spec,operation,resource,services,providers):
                raise Denied("registry or namespace denied")
        except Denied:
            return {"allowed":False,"reason":"policy denied"}
        return {"allowed":True,"reason":"scope only; execution preconditions not evaluated"}
