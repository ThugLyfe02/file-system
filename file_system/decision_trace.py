"""Recorded dependency attribution and temporal reconstruction, not causal estimation."""
import json
from .kernel import digest,integer
from .policy import require,identifier,canonical_path,authorize,Denied,Conflict,Invalid,IntegrityError
from .projection import replay

def _cursor(kernel,db,p,through):
    head=kernel._verify_ledger(db,p.tenant)
    if through is None:
        row=db.execute("SELECT seq,at_ns,digest FROM events WHERE tenant=? AND kind='projection.commit' ORDER BY seq DESC LIMIT 1",(p.tenant,)).fetchone()
    else:
        integer(through,1,head["seq"])
        row=db.execute("SELECT seq,at_ns,digest FROM events WHERE tenant=? AND seq=? AND kind='projection.commit'",(p.tenant,through)).fetchone()
    if not row:
        raise Conflict("sealed projection boundary required")
    return dict(row)

def _latest(state,table,path):
    candidates=[x for x in state[table].values() if x["path"]==path]
    return max(candidates,key=lambda x:x["version"]) if candidates else None

def reconstruct(kernel,p,path,*,through=None):
    """Metadata only, at the recorded time of an authenticated sealed cursor."""
    require(p,"admin","reviewer")
    path=canonical_path(path)
    authorize(p,path,"read")
    with kernel.transaction(write=False) as db:
        cursor=_cursor(kernel,db,p,through)
        state=replay(db,p.tenant,through=cursor["seq"])
        row=_latest(state,"memory",path)
        if not row:
            return {"cursor":cursor,"path":path,"state":"absent"}
        kernel._check_record(row)
        visited=0
        def check(item,seen,depth):
            nonlocal visited
            visited+=1
            if depth>8 or visited>128:
                return False
            key=(item["path"],item["version"])
            if key in seen or item["state"]!="trusted" or (item["expires_ns"] is not None and item["expires_ns"]<=cursor["at_ns"]):
                return False
            kernel._check_record(item)
            try:
                body=json.loads(item["body"])
            except ValueError:
                return True
            if not isinstance(body,dict) or body.get("kind")!="consolidation.v1":
                return True
            refs=body.get("excerpts")
            if not isinstance(refs,list) or not 1<=len(refs)<=16:
                return False
            for ref in refs:
                if not isinstance(ref,dict) or set(ref)!={"path","version","digest","quote"} or not isinstance(ref["quote"],str):
                    return False
                source=_latest(state,"memory",ref["path"])
                if not source or source["version"]!=ref["version"] or source["digest"]!=ref["digest"] or ref["quote"] not in source["body"]:
                    return False
                if not check(source,seen|{key},depth+1):
                    return False
            return True
        return {"cursor":cursor,"path":path,"version":row["version"],"digest":row["digest"],
                "state":row["state"],"eligible_at_cursor":check(row,set(),0),"expires_ns":row["expires_ns"]}

def explain_task(kernel,p,task_id,*,through=None,max_nodes=64):
    require(p,"admin","reviewer")
    identifier(task_id)
    integer(max_nodes,1,128)
    with kernel.transaction(write=False) as db:
        cursor=_cursor(kernel,db,p,through)
        state=replay(db,p.tenant,through=cursor["seq"])
        tasks={x["task_id"]:x for x in state["tasks"].values()}
        if task_id not in tasks:
            raise Denied("task unavailable at cursor")
        nodes={}
        edges=[]
        truncated=False
        def node(key,data):
            nonlocal truncated
            if key in nodes:
                return True
            if len(nodes)>=max_nodes:
                truncated=True
                return False
            nodes[key]={"id":key,**data}
            return True
        def edge(src,dst,kind):
            if src in nodes and dst in nodes:
                record={"from":src,"to":dst,"kind":kind}
                if record not in edges:
                    edges.append(record)
        todo=[task_id]
        seen=set()
        while todo:
            tid=todo.pop(0)
            if tid in seen:
                continue
            seen.add(tid)
            task=tasks.get(tid)
            if not task:
                raise IntegrityError("recorded task dependency missing")
            key="task:"+tid
            if not node(key,{"kind":"task","state":task["state"],"crew":task["crew"],"fence":task["fence"],
                             "payload_digest":digest(json.loads(task["payload"]))}):
                continue
            for dep in json.loads(task["dependencies"]):
                parent=tasks.get(dep)
                if not parent:
                    raise IntegrityError("recorded task dependency missing")
                if node("task:"+dep,{"kind":"task","state":parent["state"],"crew":parent["crew"],"fence":parent["fence"],
                                     "payload_digest":digest(json.loads(parent["payload"]))}):
                    edge("task:"+dep,key,"declared-dependency")
                    todo.append(dep)
            payload=json.loads(task["payload"])
            if isinstance(payload,dict) and isinstance(payload.get("plan_id"),str):
                plan=state["plan_runs"].get((p.tenant,payload["plan_id"]))
                if plan and node("plan:"+payload["plan_id"],{"kind":"plan","digest":plan["spec_hash"],"state":plan["state"]}):
                    edge("plan:"+payload["plan_id"],key,"materialized-from-plan")
                refs=payload.get("evidence",[])
                for ref in refs if isinstance(refs,list) else []:
                    if not isinstance(ref,dict) or set(ref)!={"path","version","digest"} or not isinstance(ref["path"],str) or type(ref["version"]) is not int or not isinstance(ref["digest"],str):
                        continue
                    try:
                        authorize(p,ref["path"],"read")
                    except (Denied,Invalid):
                        continue
                    mem=state["memory"].get((p.tenant,ref["path"],ref["version"]))
                    if mem and mem["digest"]==ref["digest"]:
                        mk="memory:"+ref["digest"]
                        if node(mk,{"kind":"evidence","path":ref["path"],"version":ref["version"],"digest":ref["digest"]}):
                            edge(mk,key,"cited-revision")
            # Bind event digests to recorded outcomes, not heuristic text matches.
            events=db.execute("""SELECT seq,kind,digest,at_ns FROM events WHERE tenant=? AND seq<=?
               AND kind IN ('task.claim','task.finish','task.exhausted','task.blocked','task.cancel','task.renew')
               AND json_extract(payload,'$.task_id')=? ORDER BY seq LIMIT ?""",
               (p.tenant,cursor["seq"],tid,max_nodes+1)).fetchall()
            for e in events:
                ek="event:"+str(e["seq"])
                if node(ek,{"kind":"event","event":e["kind"],"digest":e["digest"],"at_ns":e["at_ns"]}):
                    edge(key,ek,"recorded-lifecycle")
            for review in state["task_reviews"].values():
                if review["task_id"]==tid:
                    rk=f"review:{tid}:{review['fence']}"
                    if node(rk,{"kind":"review","metrics_digest":digest(json.loads(review["metrics"])),
                                "evidence_digest":digest(json.loads(review["evidence"]))}):
                        edge(key,rk,"reviewed-outcome")
        return {"cursor":cursor,"nodes":list(nodes.values()),"edges":edges,"truncated":truncated,
                "interpretation":"Recorded dependencies and attribution, not proof of causal effects."}
