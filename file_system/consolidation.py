"""Evidence-linked memory consolidation with independent review, no destructive rewrite."""
import json
from .kernel import bounded_text,integer,canonical,digest
from .policy import require,identifier,canonical_path,authorize,Denied,Conflict,Invalid
from .manifest import scope

class Consolidation:
    def __init__(self,kernel):
        self.kernel=kernel

    def _refs(self,db,p,items,*,exact=True):
        if not isinstance(items,list) or not 1<=len(items)<=16:
            raise Invalid("1..16 evidence excerpts required")
        output=[]
        seen=set()
        for item in items:
            if not isinstance(item,dict) or set(item)!={"path","version","digest","quote"}:
                raise Invalid("invalid evidence reference")
            path=canonical_path(item["path"])
            if not path.startswith("/company/"):
                raise Denied("only company memory is consolidatable")
            authorize(p,path,"read")
            scope(self.kernel,db,p,"read",path)
            integer(item["version"],1,2**31-1)
            row=self.kernel._latest(db,p,path)
            quote=bounded_text(item["quote"],2000)
            if not row or row["version"]!=item["version"] or row["digest"]!=item["digest"] or row["state"]!="trusted":
                raise Conflict("evidence is no longer the current trusted revision")
            if row["expires_ns"] is not None and row["expires_ns"]<=self.kernel.clock():
                raise Conflict("evidence expired")
            from .freshness import current
            if not current(self.kernel,db,p,row):
                raise Conflict("derived source stale")
            if quote not in row["body"]:
                raise Invalid("consolidation quote unsupported")
            key=(path,item["version"],quote)
            if key in seen:
                raise Invalid("duplicate evidence")
            seen.add(key)
            output.append(dict(item))
        return output

    def propose(self,p,proposal_id,target,*,expected_version,excerpts,title):
        require(p,"agent")
        identifier(proposal_id)
        target=canonical_path(target)
        integer(expected_version,0,2**31-1)
        bounded_text(title,256)
        # Shared summaries need an explicit review; agents never write shared paths directly.
        if not (target.startswith("/company/"+p.crew+"/consolidated/") or target.startswith("/company/shared/consolidated/")):
            raise Denied("unsupported consolidation destination")
        with self.kernel.transaction() as db:
            scope(self.kernel,db,p)
            if not target.startswith("/company/shared/consolidated/"):
                authorize(p,target,"write")
                scope(self.kernel,db,p,"write",target)
            refs=self._refs(db,p,excerpts)
            if any(x["path"]==target for x in refs):
                raise Conflict("self-dependent consolidation")
            # Cross-crew content is not accepted even if an operator altered a broad ACL.
            if any(not x["path"].startswith(("/company/"+p.crew+"/","/company/shared/")) for x in refs):
                raise Denied("source not in agent crew or shared namespace")
            old=self.kernel._latest(db,p,target)
            if (old["version"] if old else 0)!=expected_version:
                raise Conflict("consolidation target changed")
            spec={"target":target,"expected_version":expected_version,"title":title,"excerpts":refs}
            checksum=digest(spec)
            if db.execute("SELECT 1 FROM memory_proposals WHERE tenant=? AND proposal_id=?",(p.tenant,proposal_id)).fetchone():
                raise Conflict("proposal id exists")
            db.execute("INSERT INTO memory_proposals VALUES(?,?,?,?,?,'proposed',NULL)",
                       (p.tenant,proposal_id,p.subject,canonical(spec),checksum))
            self.kernel._event(db,p,"memory.consolidation.propose",{"proposal_id":proposal_id,"digest":checksum})
        return {"proposal_id":proposal_id,"spec":spec,"digest":checksum}

    def get(self,p,proposal_id):
        require(p,"admin","reviewer")
        identifier(proposal_id)
        with self.kernel.transaction(write=False) as db:
            row=db.execute("SELECT * FROM memory_proposals WHERE tenant=? AND proposal_id=?",(p.tenant,proposal_id)).fetchone()
            if not row:
                raise Denied("proposal unavailable")
            spec=json.loads(row["spec"])
            if digest(spec)!=row["spec_hash"]:
                raise Conflict("proposal digest mismatch")
            self._refs(db,p,spec["excerpts"])
            return {"proposal_id":proposal_id,"spec":spec,"digest":row["spec_hash"],"state":row["state"]}

    def review(self,p,proposal_id,*,spec_hash,approve,reason):
        require(p,"admin","reviewer")
        identifier(proposal_id)
        bounded_text(reason,512)
        if type(approve) is not bool:
            raise Invalid("invalid review decision")
        with self.kernel.transaction() as db:
            row=db.execute("SELECT * FROM memory_proposals WHERE tenant=? AND proposal_id=?",(p.tenant,proposal_id)).fetchone()
            if not row or row["state"]!="proposed" or row["spec_hash"]!=spec_hash:
                raise Conflict("proposal review mismatch")
            if row["author"]==p.subject:
                raise Denied("independent consolidation review required")
            spec=json.loads(row["spec"])
            if digest(spec)!=spec_hash:
                raise Conflict("proposal digest mismatch")
            result=None
            if approve:
                refs=self._refs(db,p,spec["excerpts"])
                target=spec["target"]
                authorize(p,target,"write")
                old=self.kernel._latest(db,p,target)
                if (old["version"] if old else 0)!=spec["expected_version"]:
                    raise Conflict("target changed")
                # Source expiration propagates; no indefinite copy of a short-lived source.
                expiry=[]
                for ref in refs:
                    source=self.kernel._latest(db,p,ref["path"])
                    if source["expires_ns"] is not None:
                        expiry.append(source["expires_ns"])
                body=canonical({"kind":"consolidation.v1","title":spec["title"],"excerpts":refs,
                                "proposal_id":proposal_id,"author":row["author"]})
                bounded_text(body)
                result=self.kernel._insert_memory(db,p,target,body,"consolidation:"+proposal_id,"trusted",
                                                  spec["expected_version"]+1,min(expiry) if expiry else None,"memory.write")
            state="approved" if approve else "rejected"
            db.execute("UPDATE memory_proposals SET state=?,reviewer=? WHERE tenant=? AND proposal_id=?",
                       (state,p.subject,p.tenant,proposal_id))
            self.kernel._event(db,p,"memory.consolidation.review",{"proposal_id":proposal_id,"digest":spec_hash,"state":state,"reason":reason})
        return {"proposal_id":proposal_id,"state":state,"memory":result}
