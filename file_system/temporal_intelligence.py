"""Sealed-cursor knowledge transition and downstream evidence invalidation.

This module reports historical visibility and revision differences, not
retroactive truth. No memory or plan is edited by the analysis.
"""
from collections import defaultdict,deque,Counter
import json

from .kernel import digest,integer
from .policy import require,authorize,canonical_path,Denied,Conflict,Invalid,IntegrityError
from .projection import replay

MAX_PATHS=4096
MAX_TASKS=4096
MAX_DEPTH=8
MAX_NODES=128

def _cursor(db,p,seq):
    integer(seq,1,2**63-1)
    row=db.execute("SELECT seq,at_ns,digest FROM events WHERE tenant=? AND seq=? AND kind='projection.commit'",
                   (p.tenant,seq)).fetchone()
    if not row:
        raise Conflict("sealed projection cursor required")
    return dict(row)

def _latest(kernel,state):
    output={}
    for entry in state["memory"].values():
        path=entry["path"]
        if path not in output or output[path]["version"]<entry["version"]:
            output[path]=entry
    if len(output)>MAX_PATHS:
        raise Conflict("knowledge graph exceeds complete analysis bound")
    for row in output.values():
        kernel._check_record(row)
    return output

def _refs(row):
    try:
        body=json.loads(row["body"])
    except (ValueError,TypeError):
        return None
    if not isinstance(body,dict) or body.get("kind")!="consolidation.v1":
        return None
    refs=body.get("excerpts")
    if not isinstance(refs,list) or not 1<=len(refs)<=16:
        raise IntegrityError("malformed committed consolidation")
    for ref in refs:
        if not isinstance(ref,dict) or set(ref)!={"path","version","digest","quote"} or not isinstance(ref["quote"],str):
            raise IntegrityError("malformed committed provenance")
        canonical_path(ref["path"])
    return refs

def _fresh(latest,path,at):
    seen=set()
    visited=0
    def visit(node,depth):
        nonlocal visited
        visited+=1
        if depth>MAX_DEPTH or visited>MAX_NODES:
            return "lineage_bound_exceeded"
        if node in seen:
            return "cycle"
        row=latest.get(node)
        if not row:
            return "missing"
        if row["state"]!="trusted":
            return "not_trusted"
        if row["expires_ns"] is not None and row["expires_ns"]<=at:
            return "expired"
        refs=_refs(row)
        if refs is None:
            return "current"
        seen.add(node)
        try:
            for ref in refs:
                source=latest.get(ref["path"])
                if not source or source["version"]!=ref["version"] or source["digest"]!=ref["digest"] or ref["quote"] not in source["body"]:
                    return "source_revision_changed"
                result=visit(ref["path"],depth+1)
                if result!="current":
                    return "source_"+result
            return "current"
        finally:
            seen.remove(node)
    return visit(path,0)

def _visible(p,path):
    try:
        authorize(p,path,"read")
        return True
    except Denied:
        return False

def _metadata(latest,path,at):
    row=latest.get(path)
    if not row:
        return {"freshness":"missing"}
    return {"version":row["version"],"digest":row["digest"],"body_digest":digest(row["body"]),
            "state":row["state"],"freshness":_fresh(latest,path,at)}

def _descendants(latest,roots):
    children=defaultdict(set)
    for path,row in latest.items():
        for ref in _refs(row) or []:
            children[ref["path"]].add(path)
    queue=deque(sorted(roots))
    seen=set(roots)
    while queue:
        node=queue.popleft()
        for child in sorted(children[node]):
            if child not in seen:
                seen.add(child)
                queue.append(child)
    return seen-set(roots)

def _affected_tasks(state,latest,affected,at,p):
    if len(state["tasks"])>MAX_TASKS:
        raise Conflict("task evidence graph exceeds complete analysis bound")
    result=[]
    for task in state["tasks"].values():
        if task["state"] not in {"queued","running"}:
            continue
        payload=json.loads(task["payload"])
        if not isinstance(payload,dict) or "plan_id" not in payload:
            continue
        refs=payload.get("evidence")
        if not isinstance(refs,list):
            raise IntegrityError("malformed committed task evidence")
        invalid=[]
        for ref in refs:
            if not isinstance(ref,dict) or set(ref)!={"path","version","digest"}:
                raise IntegrityError("malformed committed task reference")
            path=ref["path"]
            if path not in affected or not _visible(p,path):
                continue
            row=latest.get(path)
            reason=_fresh(latest,path,at)
            if not row or row["version"]!=ref["version"] or row["digest"]!=ref["digest"]:
                reason="pinned_revision_changed"
            if reason!="current":
                invalid.append({"path":path,"reason":reason,"pinned_digest":ref["digest"]})
        if invalid:
            result.append({"task_id":task["task_id"],"crew":task["crew"],"state":task["state"],"fence":task["fence"],
                           "invalid_evidence":invalid})
    return sorted(result,key=lambda x:x["task_id"])

def compare(kernel,p,paths,*,before,after,limit=128):
    require(p,"admin","reviewer","orchestrator")
    integer(limit,1,256)
    if not isinstance(paths,list) or not 1<=len(paths)<=64 or any(not isinstance(x,str) for x in paths) or len(set(paths))!=len(paths):
        raise Invalid("one to sixty-four unique knowledge paths required")
    for path in paths:
        canonical_path(path)
        authorize(p,path,"read")
    with kernel.transaction(write=False) as db:
        head=kernel._verify_ledger(db,p.tenant)
        start=_cursor(db,p,before); end=_cursor(db,p,after)
        if start["seq"]>=end["seq"] or end["at_ns"]<start["at_ns"]:
            raise Conflict("ordered sealed knowledge cursors required")
        # Refuse attribution when timestamps regress inside the historical range.
        previous=start["at_ns"]
        for event in db.execute("SELECT at_ns FROM events WHERE tenant=? AND seq>? AND seq<=? ORDER BY seq",
                                (p.tenant,before,after)):
            if event["at_ns"]<previous:
                raise IntegrityError("clock regression inside comparison range")
            previous=event["at_ns"]
        old=replay(db,p.tenant,through=before)
        new=replay(db,p.tenant,through=after)
        a=_latest(kernel,old); b=_latest(kernel,new)
        descendants=(_descendants(a,paths)|_descendants(b,paths))
        visible=sorted(path for path in descendants if _visible(p,path))
        affected=set(paths)|set(visible)
        results=[]
        for path in sorted(affected):
            x=_metadata(a,path,start["at_ns"]); y=_metadata(b,path,end["at_ns"])
            if x==y:
                continue
            if x["freshness"]=="missing":
                kind="appeared"
            elif y["freshness"]=="missing":
                kind="disappeared"
            elif x["body_digest"]!=y["body_digest"]:
                kind="content_changed"
            elif x["freshness"]!=y["freshness"]:
                kind="freshness_changed"
            else:
                kind="revision_or_metadata_changed"
            results.append({"path":path,"root":path in paths,"transition":kind,"before":x,"after":y})
        tasks=_affected_tasks(new,b,affected,end["at_ns"],p)
        return {"head":head,"before":start,"after":end,"changes":results[:limit],"changes_count":len(results),
                "changes_truncated":len(results)>limit,"visible_descendants":len(visible),
                "affected_active_tasks":tasks[:limit],"affected_task_count":len(tasks),"tasks_truncated":len(tasks)>limit,
                "transition_counts":dict(Counter(x["transition"] for x in results)),
                "evidence_digest":digest({"changes":results,"tasks":tasks}),
                "disposition":"historical_analysis_only",
                "limitations":"Current authorization governs visible paths; historical freshness is evaluated at sealed event times. Impact is evidence invalidation, not causal business loss."}
