"""Conservative, review-bound repair of stale derived memories.

Only existing literal excerpts can be refreshed automatically. Changed claims
require a new human-authored consolidation; no model invents replacement facts.
"""
import json
from .kernel import canonical,digest,bounded_text,integer
from .policy import require,identifier,canonical_path,authorize,Denied,Conflict,Invalid,IntegrityError
from .freshness import current
from .consolidation import Consolidation

def inspect(kernel,db,p,path):
    authorize(p,path,"read")
    row=kernel._latest(db,p,path)
    if not row or row["state"]!="trusted":
        raise Conflict("trusted derivative unavailable")
    kernel._check_record(row)
    try:
        body=json.loads(row["body"])
    except ValueError as exc:
        raise Invalid("not a structured consolidation") from exc
    if not isinstance(body,dict) or body.get("kind")!="consolidation.v1":
        raise Invalid("not a structured consolidation")
    refs=body.get("excerpts")
    if not isinstance(refs,list) or not 1<=len(refs)<=16:
        raise IntegrityError("malformed consolidation")
    return row,body

def draft(kernel,db,p,path):
    row,body=inspect(kernel,db,p,path)
    if current(kernel,db,p,row):
        return {"state":"current","target":path,"version":row["version"],"digest":row["digest"]}
    if row["expires_ns"] is not None and row["expires_ns"]<=kernel.clock():
        # Do not resurrect original content after its approved expiry.
        return {"state":"abstain","target":path,"reason":"target_expired"}
    replacement=[]
    blockers=[]
    for ref in body["excerpts"]:
        if not isinstance(ref,dict) or set(ref)!={"path","version","digest","quote"}:
            raise IntegrityError("malformed lineage reference")
        authorize(p,ref["path"],"read")
        source=kernel._latest(db,p,ref["path"])
        if not source or not current(kernel,db,p,source):
            blockers.append({"path":ref["path"],"reason":"source_unavailable_or_stale"})
        elif ref["quote"] not in source["body"]:
            blockers.append({"path":ref["path"],"reason":"literal_claim_changed"})
        else:
            replacement.append({"path":ref["path"],"version":source["version"],"digest":source["digest"],"quote":ref["quote"]})
    if blockers:
        return {"state":"abstain","target":path,"blockers":blockers}
    spec={"target":path,"expected_version":row["version"],"expected_digest":row["digest"],
          "title":body["title"],"excerpts":replacement,"original_expiry":row["expires_ns"]}
    return {"state":"repairable","spec":spec,"digest":digest(spec)}

class RepairDesk:
    def __init__(self,kernel):
        self.kernel=kernel

    def scan(self,p,*,after="",limit=25):
        require(p,"admin","reviewer","orchestrator")
        integer(limit,1,100)
        if after:
            canonical_path(after)
        with self.kernel.transaction(write=False) as db:
            rows=db.execute("""SELECT m.* FROM memory m WHERE m.tenant=? AND m.path>?
                AND m.state='trusted' AND json_valid(m.body) AND json_extract(m.body,'$.kind')='consolidation.v1'
                AND NOT EXISTS(SELECT 1 FROM memory n WHERE n.tenant=m.tenant AND n.path=m.path AND n.version>m.version)
                ORDER BY m.path LIMIT ?""",(p.tenant,after,limit+1)).fetchall()
            output=[]
            for row in rows[:limit]:
                try:
                    item=draft(self.kernel,db,p,row["path"])
                except Denied:
                    continue
                # Scan returns metadata only; proposals disclose reviewed literal excerpts.
                if item["state"]!="current":
                    output.append({"target":row["path"],"version":row["version"],"state":item["state"],
                                   "reason":item.get("reason"),"blockers":item.get("blockers",[])})
            return {"items":output,"next_after":rows[limit-1]["path"] if len(rows)>limit else None}

    def preview(self,p,path):
        require(p,"admin","reviewer","orchestrator")
        path=canonical_path(path)
        with self.kernel.transaction(write=False) as db:
            return draft(self.kernel,db,p,path)

    def propose(self,p,repair_id,path,*,reason):
        require(p,"admin","orchestrator")
        identifier(repair_id)
        path=canonical_path(path)
        bounded_text(reason,512)
        with self.kernel.transaction() as db:
            proposal=draft(self.kernel,db,p,path)
            if proposal["state"]!="repairable":
                raise Conflict("no exact repair available")
            spec=proposal["spec"]|{"reason":reason}
            checksum=digest(spec)
            if db.execute("SELECT 1 FROM repair_runs WHERE tenant=? AND repair_id=?",(p.tenant,repair_id)).fetchone():
                raise Conflict("repair id exists")
            db.execute("INSERT INTO repair_runs VALUES(?,?,?,?,?,'proposed',NULL)",(p.tenant,repair_id,p.subject,canonical(spec),checksum))
            self.kernel._event(db,p,"repair.propose",{"repair_id":repair_id,"spec_digest":checksum,"target":path})
        return {"repair_id":repair_id,"spec":spec,"digest":checksum}

    def review(self,p,repair_id,*,spec_hash,approve,reason):
        require(p,"admin","reviewer")
        identifier(repair_id)
        bounded_text(reason,1024)
        if type(approve) is not bool:
            raise Invalid("boolean decision required")
        with self.kernel.transaction() as db:
            row=db.execute("SELECT * FROM repair_runs WHERE tenant=? AND repair_id=?",(p.tenant,repair_id)).fetchone()
            if not row or row["state"]!="proposed" or row["spec_hash"]!=spec_hash:
                raise Conflict("repair review mismatch")
            if p.subject==row["author"]:
                raise Denied("independent repair review required")
            spec=json.loads(row["spec"])
            if digest(spec)!=spec_hash:
                raise IntegrityError("repair digest mismatch")
            result=None
            if approve:
                fresh=draft(self.kernel,db,p,spec["target"])
                original={k:v for k,v in spec.items() if k!="reason"}
                if fresh["state"]!="repairable" or fresh["spec"]!=original:
                    raise Conflict("repair evidence changed")
                authorize(p,spec["target"],"write")
                refs=Consolidation(self.kernel)._refs(db,p,spec["excerpts"])
                expiry=[spec["original_expiry"]] if spec["original_expiry"] is not None else []
                for ref in refs:
                    source=self.kernel._latest(db,p,ref["path"])
                    if source["expires_ns"] is not None:
                        expiry.append(source["expires_ns"])
                body=canonical({"kind":"consolidation.v1","title":spec["title"],"excerpts":refs,
                                "repair_id":repair_id,"previous_digest":spec["expected_digest"],"author":row["author"]})
                result=self.kernel._insert_memory(db,p,spec["target"],bounded_text(body),"repair:"+repair_id,
                                                  "trusted",spec["expected_version"]+1,min(expiry) if expiry else None,"memory.write")
            state="approved" if approve else "rejected"
            db.execute("UPDATE repair_runs SET state=?,reviewer=? WHERE tenant=? AND repair_id=?",(state,p.subject,p.tenant,repair_id))
            self.kernel._event(db,p,"repair.review",{"repair_id":repair_id,"state":state,"digest":spec_hash,"reason":reason})
        return {"state":state,"memory":result}
