"""Versioned declarative agent definitions and enforced perception/action scope."""
import json
from .kernel import canonical,digest,bounded_text,integer
from .policy import canonical_path,identifier,require,authorize,Principal,CREWS,Denied,Invalid,Conflict,IntegrityError

def validate(manifest):
    if not isinstance(manifest,dict) or set(manifest)!={"apiVersion","kind","subject","crew","spec"}:
        raise Invalid("invalid manifest envelope")
    if manifest["apiVersion"]!="filesys/v1" or manifest["kind"]!="Agent":
        raise Invalid("unsupported manifest kind or version")
    subject=identifier(manifest["subject"])
    crew=manifest["crew"]
    if crew not in CREWS:
        raise Invalid("unknown crew")
    spec=manifest["spec"]
    if not isinstance(spec,dict) or set(spec)!={"read_prefixes","write_prefixes","services","providers","claim_tasks"}:
        raise Invalid("invalid agent spec")
    if type(spec["claim_tasks"]) is not bool:
        raise Invalid("invalid task permission")
    for key in ("read_prefixes","write_prefixes","services","providers"):
        values=spec[key]
        if not isinstance(values,list) or len(values)>50 or any(not isinstance(x,str) for x in values) or len(set(values))!=len(values):
            raise Invalid("invalid manifest allowlist")
        for item in values:
            if key.endswith("prefixes"):
                canonical_path(item)
            else:
                identifier(item)
    return subject,crew,spec

def latest(db,tenant,subject):
    return db.execute("SELECT * FROM agent_manifests WHERE tenant=? AND subject=? ORDER BY version DESC LIMIT 1",
                      (tenant,subject)).fetchone()

def scope(kernel,db,p,operation=None,resource=None):
    if p.role!="agent":
        return
    hold=db.execute("SELECT state FROM agent_holds WHERE tenant=? AND subject=?",(p.tenant,p.subject)).fetchone()
    if hold and hold["state"]=="held":
        raise Denied("agent suspended")
    row=latest(db,p.tenant,p.subject)
    strict=db.execute("SELECT 1 FROM tenant_enforcement WHERE tenant=?",(p.tenant,)).fetchone()
    if not row:
        if strict:
            raise Denied("approved agent manifest required")
        return
    if row["state"]!="active":
        raise Denied("agent manifest inactive")
    manifest=json.loads(row["manifest"])
    if digest(manifest)!=row["manifest_hash"]:
        raise IntegrityError("manifest digest mismatch")
    subject,crew,spec=validate(manifest)
    if subject!=p.subject or crew!=p.crew:
        raise Denied("manifest identity mismatch")
    if operation is None:
        return
    if operation in {"read","write"}:
        prefixes=spec[operation+"_prefixes"]
        if not any(resource==prefix or resource.startswith(prefix+"/") for prefix in prefixes):
            raise Denied("manifest perception or write scope denied")
    elif operation in {"service","provider"}:
        if resource not in spec[operation+"s"]:
            raise Denied("manifest action scope denied")
    elif operation=="task":
        if not spec["claim_tasks"]:
            raise Denied("manifest task claim denied")
    else:
        raise Denied("unknown manifest operation")

class Registry:
    def __init__(self,kernel):
        self.kernel=kernel

    def propose(self,p,manifest,*,expected_version):
        require(p,"admin")
        subject,crew,spec=validate(manifest)
        integer(expected_version,0,2**31-1)
        identity=Principal(p.tenant,subject,"agent",crew)
        for mode in ("read","write"):
            for path in spec[mode+"_prefixes"]:
                authorize(identity,path,mode)
        with self.kernel.transaction() as db:
            old=latest(db,p.tenant,subject)
            if (old["version"] if old else 0)!=expected_version:
                raise Conflict("manifest revision changed")
            # A proposed changed manifest disables active operations pending review.
            version=expected_version+1
            checksum=digest(manifest)
            db.execute("INSERT INTO agent_manifests VALUES(?,?,?,?,?,'proposed',?,NULL)",
                       (p.tenant,subject,version,canonical(manifest),checksum,p.subject))
            self.kernel._event(db,p,"agent.manifest.propose",{"subject":subject,"version":version,"digest":checksum})
        return {"subject":subject,"version":version,"digest":checksum,"state":"proposed"}

    def activate(self,p,subject,*,version,manifest_hash):
        require(p,"admin","reviewer")
        identifier(subject)
        integer(version,1,2**31-1)
        with self.kernel.transaction() as db:
            row=latest(db,p.tenant,subject)
            if not row or row["version"]!=version or row["state"]!="proposed" or row["manifest_hash"]!=manifest_hash:
                raise Conflict("manifest review mismatch")
            if row["author"]==p.subject or subject==p.subject:
                raise Denied("independent manifest review required")
            if digest(json.loads(row["manifest"]))!=manifest_hash:
                raise IntegrityError("manifest integrity mismatch")
            db.execute("UPDATE agent_manifests SET state='active',reviewer=? WHERE tenant=? AND subject=? AND version=?",
                       (p.subject,p.tenant,subject,version))
            self.kernel._event(db,p,"agent.manifest.activate",{"subject":subject,"version":version,"digest":manifest_hash})
        return {"subject":subject,"version":version,"state":"active"}

    def get(self,p,subject):
        identifier(subject)
        if p.role not in {"admin","reviewer","orchestrator"} and p.subject!=subject:
            raise Denied("manifest inaccessible")
        with self.kernel.transaction(write=False) as db:
            row=latest(db,p.tenant,subject)
            if not row:
                raise Denied("manifest unavailable")
            data=dict(row)
            data["manifest"]=json.loads(data["manifest"])
            if digest(data["manifest"])!=data["manifest_hash"]:
                raise IntegrityError("manifest digest mismatch")
            return data

    def enforce(self,p,*,reason):
        require(p,"admin")
        bounded_text(reason,512)
        with self.kernel.transaction() as db:
            if db.execute("SELECT 1 FROM tenant_enforcement WHERE tenant=?",(p.tenant,)).fetchone():
                raise Conflict("strict manifest enforcement already enabled")
            db.execute("INSERT INTO tenant_enforcement VALUES(?,?,?)",(p.tenant,self.kernel.clock(),p.subject))
            db.execute("UPDATE trust SET score=0,level=1,updated_ns=? WHERE tenant=?",(self.kernel.clock(),p.tenant))
            self.kernel._event(db,p,"agent.enforcement.enable",{"reason":reason})
        return {"strict":True}
