"""Conservative provenance freshness for approved derived memory.

Internal lineage checks do not expose source content, even where a reviewer
explicitly shared an excerpt across crews. Stale derivatives abstain on reads.
"""
import json
from .policy import require,authorize,Denied
from .manifest import scope

MAX_DEPTH=8
MAX_NODES=128

def current(kernel,db,p,row):
    seen=set()
    visited=0
    def check(item,depth):
        nonlocal visited
        visited+=1
        if depth>MAX_DEPTH or visited>MAX_NODES:
            return False
        key=(item["path"],item["version"])
        if key in seen:
            return False
        if item["state"]!="trusted" or (item["expires_ns"] is not None and item["expires_ns"]<=kernel.clock()):
            return False
        kernel._check_record(item)
        try:
            body=json.loads(item["body"])
        except (ValueError,TypeError):
            return True
        if not isinstance(body,dict) or body.get("kind")!="consolidation.v1":
            return True
        refs=body.get("excerpts")
        if not isinstance(refs,list) or not 1<=len(refs)<=16:
            return False
        seen.add(key)
        try:
            for ref in refs:
                if not isinstance(ref,dict) or set(ref)!={"path","version","digest","quote"}:
                    return False
                if not isinstance(ref["path"],str) or not isinstance(ref["quote"],str):
                    return False
                source=kernel._latest(db,p,ref["path"])
                if not source or source["version"]!=ref["version"] or source["digest"]!=ref["digest"] or ref["quote"] not in source["body"]:
                    return False
                if not check(source,depth+1):
                    return False
            return True
        finally:
            seen.remove(key)
    return check(row,0)

def report(kernel,p):
    require(p,"admin","reviewer","orchestrator")
    with kernel.transaction(write=False) as db:
        stale=[]
        checked=0
        rows=db.execute("""SELECT m.* FROM memory m WHERE m.tenant=? AND m.state='trusted'
        AND NOT EXISTS(SELECT 1 FROM memory n WHERE n.tenant=m.tenant AND n.path=m.path AND n.version>m.version)
        ORDER BY m.path""",(p.tenant,))
        for row in rows:
            try:
                authorize(p,row["path"],"read")
            except Denied:
                continue
            checked+=1
            if not current(kernel,db,p,row):
                stale.append({"path":row["path"],"version":row["version"],"digest":row["digest"]})
        return {"checked":checked,"stale":stale,"state":"review_required" if stale else "current"}
