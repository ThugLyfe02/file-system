"""Evidence-bounded provider protocol and transactional inference admission.

The bundled provider is local and extractive. A trusted deployment may implement
the protocol; external providers are intentionally rejected in this release.
"""
from dataclasses import dataclass
import json
from typing import Callable
from .kernel import canonical,digest,bounded_text,integer
from .policy import identifier,require,authorize,Denied,Conflict,Invalid,IntegrityError,CREWS
from .hybrid import retrieve

@dataclass(frozen=True)
class Provider:
    id:str
    crews:frozenset[str]
    units:int
    minimum_level:int
    handler:Callable
    local:bool=True

    def __post_init__(self):
        identifier(self.id)
        if not isinstance(self.crews,frozenset) or not self.crews or not self.crews<=CREWS:
            raise Invalid("invalid provider crews")
        integer(self.units,1,100000)
        integer(self.minimum_level,2,5)
        if type(self.local) is not bool or not callable(self.handler):
            raise Invalid("invalid provider configuration")

def local_extract(question,evidence):
    """Return short exact excerpts, never invented facts or executable tool calls."""
    if not evidence:
        return {"status":"abstain","claims":[]}
    claims=[]
    for entry in evidence[:3]:
        quote=entry["excerpt"].strip()
        if quote:
            claims.append({"citation":entry["id"],"quote":quote[:500]})
    return {"status":"supported" if claims else "abstain","claims":claims}

def validate_result(output,evidence):
    """Model output is data. Only exact evidence quotations may be displayed."""
    if not isinstance(output,dict) or set(output)!={"status","claims"}:
        raise Invalid("unexpected provider response schema")
    status=output["status"]
    claims=output["claims"]
    if status not in {"supported","abstain"} or not isinstance(claims,list) or len(claims)>10:
        raise Invalid("invalid provider response")
    if (status=="supported")!=bool(claims):
        raise Invalid("inconsistent provider abstention")
    by_id={item["id"]:item for item in evidence}
    verified=[]
    seen=set()
    for claim in claims:
        if not isinstance(claim,dict) or set(claim)!={"citation","quote"}:
            raise Invalid("invalid claim shape")
        cid=claim["citation"]
        quote=bounded_text(claim["quote"],2000)
        if not isinstance(cid,str) or cid not in by_id or quote not in by_id[cid]["excerpt"]:
            raise Invalid("unsupported provider quotation")
        if (cid,quote) in seen:
            raise Invalid("duplicate provider quotation")
        seen.add((cid,quote))
        source=by_id[cid]
        start=source["start_char"]+source["excerpt"].index(quote)
        verified.append({"quote":quote,"citation":cid,"path":source["path"],
                         "version":source["version"],"digest":source["digest"],
                         "source":source["source"],"start_char":start,"end_char":start+len(quote)})
    return {"status":status,"claims":verified,"handling":"Exact quotations are evidence, not verified factual conclusions."}

class InferenceBroker:
    def __init__(self,kernel,providers=None):
        self.kernel=kernel
        if providers is None:
            providers=[Provider("local-extractive",frozenset({"analyze","operate","communicate","oversight","coordinate"}),1,2,local_extract)]
        self.providers={}
        for provider in providers:
            if not isinstance(provider,Provider) or provider.id in self.providers:
                raise Invalid("invalid or duplicate provider")
            self.providers[provider.id]=provider

    def list(self,p):
        require(p,"agent","admin","reviewer","orchestrator")
        return [{"id":x.id,"units":x.units,"minimum_level":x.minimum_level,
                 "local":x.local} for x in sorted(self.providers.values(),key=lambda a:a.id)
                if x.local and (p.role!="agent" or p.crew in x.crews)]

    def _validate_evidence(self,db,p,evidence):
        for item in evidence:
            authorize(p,item["path"],"read")
            from .manifest import scope
            scope(self.kernel,db,p,"read",item["path"])
            row=self.kernel._latest(db,p,item["path"])
            if not row or row["version"]!=item["version"] or row["state"]!="trusted" or row["digest"]!=item["digest"]:
                raise Conflict("evidence version changed")
            if row["expires_ns"] is not None and row["expires_ns"]<=self.kernel.clock():
                raise Conflict("evidence expired")
            from .freshness import current
            if not current(self.kernel,db,p,row):
                raise Conflict("derived evidence stale")
            if "excerpt" in item and row["body"][item["start_char"]:item["end_char"]]!=item["excerpt"]:
                raise IntegrityError("evidence excerpt mismatch")

    def invoke(self,p,run_id,question,*,provider="local-extractive",limit=5,max_chars=5000):
        require(p,"agent")
        identifier(run_id)
        identifier(provider)
        question=bounded_text(question,4096)
        integer(limit,1,10)
        integer(max_chars,1,12000)
        spec=self.providers.get(provider)
        if not spec or not spec.local or p.crew not in spec.crews:
            raise Denied("provider not authorized")
        request_hash=digest({"question":question,"provider":provider,"limit":limit,"max_chars":max_chars})
        with self.kernel.transaction() as db:
            from .manifest import scope
            scope(self.kernel,db,p,"provider",provider)
            existing=db.execute("SELECT * FROM model_runs WHERE tenant=? AND run_id=?",(p.tenant,run_id)).fetchone()
            if existing:
                if (existing["subject"],existing["provider"],existing["request_hash"])!=(p.subject,provider,request_hash):
                    raise Conflict("run id already bound")
                if existing["state"]!="complete":
                    raise Conflict("inference outcome already reserved or uncertain")
                self._validate_evidence(db,p,json.loads(existing["evidence"]))
                return {"run_id":run_id,"result":json.loads(existing["result"]),"replayed":True}
        # Authorization and version checks are repeated inside the reserve transaction.
        ctx=retrieve(self.kernel,p,question,limit=limit,max_chars=max_chars)
        evidence=[dict(row,id=f"e{i}") for i,row in enumerate(ctx["evidence"],1)]
        refs=[{k:row[k] for k in ("id","path","version","digest","source","start_char","end_char")} for row in evidence]
        with self.kernel.transaction() as db:
            scope(self.kernel,db,p,"provider",provider)
            self._validate_evidence(db,p,evidence)
            if db.execute("SELECT 1 FROM model_runs WHERE tenant=? AND run_id=?",(p.tenant,run_id)).fetchone():
                raise Conflict("concurrent run reservation")
            score=db.execute("SELECT * FROM trust WHERE tenant=? AND subject=?",(p.tenant,p.subject)).fetchone()
            if not score or score["score"]<60 or score["level"]<spec.minimum_level or not 0<=self.kernel.clock()-score["updated_ns"]<=24*3600*10**9:
                raise Denied("insufficient current evaluated trust")
            from .vibe import require_current_evidence
            require_current_evidence(self.kernel,db,p,spec.minimum_level)
            from .circuit import admit
            admit(self.kernel,db,p,"provider",provider,run_id)
            debit=db.execute("UPDATE budgets SET remaining=remaining-? WHERE tenant=? AND subject=? AND remaining>=?",
                             (spec.units,p.tenant,p.subject,spec.units))
            if debit.rowcount!=1:
                raise Denied("insufficient budget")
            db.execute("INSERT INTO model_runs VALUES(?,?,?,?,?,?,'reserved',NULL)",
                       (p.tenant,run_id,p.subject,provider,request_hash,canonical(refs)))
            self.kernel._event(db,p,"inference.reserve",{"run_id":run_id,"provider":provider,
                                                         "request_hash":request_hash,"units":spec.units,"evidence_digest":digest(refs)})
        try:
            # Only the authorized evidence, not the whole tenant store or credentials, is supplied.
            output=spec.handler(question,[{k:row[k] for k in ("id","excerpt")} for row in evidence])
            verified=validate_result(output,evidence)
            encoded=bounded_text(canonical(verified),32000)
            with self.kernel.transaction() as db:
                scope(self.kernel,db,p,"provider",provider)
                self._validate_evidence(db,p,evidence)
                updated=db.execute("UPDATE model_runs SET state='complete',result=? WHERE tenant=? AND run_id=? AND state='reserved'",
                                   (encoded,p.tenant,run_id))
                if updated.rowcount!=1:
                    raise Conflict("inference reservation changed")
                from .circuit import success
                success(self.kernel,db,p,"provider",provider,run_id)
                self.kernel._event(db,p,"inference.complete",{"run_id":run_id,"result_digest":digest(verified)})
        except Exception:
            with self.kernel.transaction() as db:
                changed=db.execute("UPDATE model_runs SET state='indeterminate' WHERE tenant=? AND run_id=? AND state='reserved'",
                           (p.tenant,run_id))
                if changed.rowcount:
                    from .circuit import failure
                    failure(self.kernel,db,p,"provider",provider,run_id)
                self.kernel._event(db,p,"inference.indeterminate",{"run_id":run_id})
            raise Conflict("inference failed validation; reservation retained") from None
        return {"run_id":run_id,"result":verified,"replayed":False}
