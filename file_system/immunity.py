"""Incident memory and dependency blast radius, strictly advisory.

Exact structural signatures deliberately omit task IDs, owners and payloads.
A matching incident is analogous evidence, not a proven root cause.
"""
from collections import defaultdict,deque,Counter
import json
from .kernel import digest,integer
from .policy import require,Invalid,IntegrityError,Conflict
from .projection import verify
from .healing import _stale,_dispatches

MAX_TASKS=4096
MAX_INCIDENTS=1024
BAD={"failed","blocked","canceled"}
ACTIVE={"running","queued"}

def _signature(crew,reason,attempts,bound):
    return {"crew":crew,"reason":reason,"attempt_band":min(3,attempts),"bound_dispatch":bound}

def _history(db,p):
    rows=db.execute("""SELECT * FROM healing_incidents WHERE tenant=? AND kind='task'
                       ORDER BY opened_ns DESC,incident_id LIMIT ?""",(p.tenant,MAX_INCIDENTS+1)).fetchall()
    result=defaultdict(list)
    for row in rows[:MAX_INCIDENTS]:
        evidence=json.loads(row["evidence"])
        if digest(evidence)!=row["evidence_hash"]:
            raise IntegrityError("incident evidence mismatch")
        details=evidence["details"]
        if "crew" not in details or "attempts" not in details:
            continue
        signature=_signature(details["crew"],row["reason"],details["attempts"],
                             bool(details.get("dispatches") or details.get("dispatch_list_truncated")))
        # Closure overwrites resolution in the current projection. Recovery is
        # identified using the original immutable recovery event, not the word
        # 'closed', which may only mean containment.
        recovered=db.execute("""SELECT digest FROM events WHERE tenant=? AND kind='healing.recovered'
                                AND json_extract(payload,'$.incident_id')=? ORDER BY seq LIMIT 1""",
                             (p.tenant,row["incident_id"])).fetchone()
        result[digest(signature)].append({"incident_id":row["incident_id"],"signature":signature,
             "state":row["state"],"evidence_digest":row["evidence_hash"],
             "recovery_event":recovered["digest"] if recovered else None})
    return result,len(rows)>MAX_INCIDENTS

def _graph(rows):
    tasks={x["task_id"]:x for x in rows}
    children=defaultdict(list)
    parents={}
    degree={}
    for task in rows:
        tid=task["task_id"]
        deps=json.loads(task["dependencies"])
        if not isinstance(deps,list) or len(deps)!=len(set(deps)) or any(x not in tasks for x in deps):
            raise IntegrityError("incomplete or invalid task dependency graph")
        parents[tid]=deps
        degree[tid]=len(deps)
        for dep in deps:
            children[dep].append(tid)
    queue=deque(sorted(x for x in degree if not degree[x]))
    seen=0
    while queue:
        node=queue.popleft()
        seen+=1
        for child in children[node]:
            degree[child]-=1
            if degree[child]==0:
                queue.append(child)
    if seen!=len(tasks):
        raise IntegrityError("dependency cycle")
    return tasks,parents,children

def _blast(root,tasks,children):
    pending=deque([(root,0)])
    distances={root:0}
    while pending:
        node,depth=pending.popleft()
        for child in children[node]:
            if child not in distances:
                distances[child]=depth+1
                pending.append((child,depth+1))
    del distances[root]
    live=[node for node in distances if tasks[node]["state"] in ACTIVE]
    by_crew=Counter(tasks[node]["crew"] for node in live)
    return {"descendants":len(distances),"active_descendants":len(live),"active_by_crew":dict(by_crew),
            "max_shortest_path":max(distances.values(),default=0),
            "active_ids":sorted(live)[:32],"ids_truncated":len(live)>32}

def _advice(reason,bound):
    if bound:
        return "review_bound_dispatch_and_reconcile_before_any_retry"
    return {
        "expired_after_dispatch":"reconcile_before_retry",
        "expired_without_bound_dispatch":"inspect_lease_and_watchdog",
        "retry_exhausted":"inspect_worker_and_capacity",
        "lease_near_expiry":"inspect_worker_progress",
        "failed_dependency":"inspect_failed_ancestor",
        "stale_plan":"obtain_reviewed_current_evidence",
        "terminal_failure":"inspect_terminal_outcome",
    }[reason]

def assess(kernel,p,*,limit=64,near_seconds=30):
    require(p,"admin","reviewer","orchestrator")
    integer(limit,1,128)
    integer(near_seconds,1,120)
    with kernel.transaction(write=False) as db:
        head=kernel._verify_ledger(db,p.tenant)
        verify(db,p.tenant)
        rows=db.execute("SELECT * FROM tasks WHERE tenant=? ORDER BY task_id LIMIT ?",
                        (p.tenant,MAX_TASKS+1)).fetchall()
        if len(rows)>MAX_TASKS:
            raise Conflict("dependency graph exceeds complete analysis bound")
        tasks,parents,children=_graph(rows)
        history,truncated=_history(db,p)
        now=kernel.clock()
        findings=[]
        for tid,task in tasks.items():
            state=task["state"]
            reasons=[]
            if state in BAD:
                reasons.append("terminal_failure")
            if state in ACTIVE:
                if any(tasks[x]["state"] in BAD for x in parents[tid]):
                    reasons.append("failed_dependency")
                if _stale(kernel,db,p,task):
                    reasons.append("stale_plan")
                if state=="running":
                    if task["lease_ns"]<=now:
                        reasons.append("expired_without_bound_dispatch" if task["attempts"]<3 else "retry_exhausted")
                    elif task["lease_ns"]<=now+near_seconds*10**9:
                        reasons.append("lease_near_expiry")
            if not reasons:
                continue
            refs,overflow=_dispatches(db,p,task) if state=="running" or task["owner"] else ([],False)
            bound=bool(refs or overflow)
            blast=_blast(tid,tasks,children)
            for reason in reasons:
                if reason in {"expired_without_bound_dispatch","retry_exhausted"} and bound:
                    reason="expired_after_dispatch"
                signature=_signature(task["crew"],reason,task["attempts"],bound)
                matches=history.get(digest(signature),[])
                findings.append({"task_id":tid,"fence":task["fence"],"state":state,"signature":signature,
                    "signature_digest":digest(signature),"blast_radius":blast,"bound_dispatches":len(refs),
                    "dispatch_list_truncated":overflow,"historical_matches":len(matches),
                    "verified_recoveries":sum(x["recovery_event"] is not None for x in matches),
                    "historical_evidence":matches[:5],"recommendation":_advice(reason,bound)})
        # No invented probability or causal rank. Direct effect uncertainty wins,
        # followed by downstream current impact and exact historical recurrence.
        findings.sort(key=lambda x:(-int(x["signature"]["bound_dispatch"]),
                     -x["blast_radius"]["active_descendants"],-x["historical_matches"],
                     x["task_id"],x["signature"]["reason"]))
        return {"head":head,"task_count":len(tasks),"finding_count":len(findings),"findings":findings[:limit],
                "findings_truncated":len(findings)>limit,"history_truncated":truncated,
                "history_signatures":len(history),"mode":"advisory_only",
                "limitations":"Reachability is an upper bound, signatures are analogies; no causal or automatic remediation claim."}
