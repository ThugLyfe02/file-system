"""Durable DAG execution with expiring leases and fencing tokens."""
import json
from .policy import identifier, require, CREWS, Invalid, Conflict, Denied
from .kernel import canonical, integer, bounded_text

MAX_ATTEMPTS = 3

def submit(kernel, p, task_id, crew, payload, dependencies):
    require(p, "orchestrator", "admin")
    identifier(task_id)
    if crew not in CREWS:
        raise Invalid("unknown crew")
    data = canonical(payload)
    bounded_text(data, 32_000)
    if not isinstance(dependencies, (tuple, list)) or len(dependencies) > 100:
        raise Invalid("invalid dependencies")
    dependencies = [identifier(d) for d in dependencies]
    if task_id in dependencies or len(set(dependencies)) != len(dependencies):
        raise Invalid("self or duplicate dependency")
    with kernel.transaction() as db:
        if db.execute("SELECT 1 FROM tasks WHERE tenant=? AND task_id=?", (p.tenant, task_id)).fetchone():
            raise Conflict("task already exists")
        for dep in dependencies:
            if not db.execute("SELECT 1 FROM tasks WHERE tenant=? AND task_id=?", (p.tenant, dep)).fetchone():
                raise Invalid("dependencies must already exist in tenant")
        # Edges only point to previously existing tasks, so cycles cannot be introduced.
        db.execute("INSERT INTO tasks(tenant,task_id,crew,payload,dependencies,state) VALUES(?,?,?,?,?,?)",
                   (p.tenant, task_id, crew, data, canonical(dependencies), "queued"))
        kernel._event(db, p, "task.submit", {"task_id": task_id, "crew": crew, "dependencies": dependencies})
    return {"task_id": task_id, "state": "queued"}

def validate_task_evidence(kernel,db,p,row):
    """Check planned evidence at every lease boundary, not only initial claim."""
    payload=json.loads(row["payload"])
    if not isinstance(payload,dict) or "plan_id" not in payload:
        return
    from .policy import authorize
    from .freshness import current
    from .manifest import scope
    refs=payload.get("evidence")
    if not isinstance(refs,list) or len(refs)>20:
        raise Conflict("invalid planned evidence")
    try:
        for ref in refs:
            if not isinstance(ref,dict) or set(ref)!={"path","version","digest"}:
                raise Conflict("invalid planned evidence")
            authorize(p,ref["path"],"read")
            scope(kernel,db,p,"read",ref["path"])
            source=kernel._latest(db,p,ref["path"])
            if not source or source["version"]!=ref["version"] or source["digest"]!=ref["digest"] or not current(kernel,db,p,source):
                raise Conflict("plan evidence stale")
    except (Invalid,TypeError,KeyError) as exc:
        raise Conflict("invalid planned evidence") from exc

def claim(kernel, p, lease_seconds):
    require(p, "agent")
    integer(lease_seconds, 1, 3600)
    with kernel.transaction() as db:
        from .manifest import scope
        scope(kernel,db,p,"task")
        now = kernel.clock()
        from .rsi import checkpoint
        from .healing import recover_expired
        checkpoint(kernel,db,p,p.crew)
        recover_expired(kernel,db,p,crew=p.crew)
        rows = db.execute("SELECT * FROM tasks WHERE tenant=? AND crew=? AND state='queued' ORDER BY task_id",
                          (p.tenant, p.crew)).fetchall()
        from .rsi import order_candidates,record_claim
        rows,rollout,exposed=order_candidates(kernel,db,p,rows)
        for row in rows:
            states = [db.execute("SELECT state FROM tasks WHERE tenant=? AND task_id=?", (p.tenant, d)).fetchone()["state"]
                      for d in json.loads(row["dependencies"])]
            if any(state in {"failed", "blocked", "canceled"} for state in states):
                db.execute("UPDATE tasks SET state='blocked' WHERE tenant=? AND task_id=?", (p.tenant, row["task_id"]))
                kernel._event(db, p, "task.blocked", {"task_id": row["task_id"]})
                continue
            if not all(state == "complete" for state in states):
                continue
            try:
                validate_task_evidence(kernel,db,p,row)
            except Denied:
                continue
            except Conflict:
                db.execute("UPDATE tasks SET state='blocked',lease_ns=NULL WHERE tenant=? AND task_id=?",(p.tenant,row["task_id"]))
                kernel._event(db,p,"task.blocked",{"task_id":row["task_id"],"reason":"plan_evidence_stale"})
                continue
            fence = row["fence"]+1
            from .decision_regret import capture
            capture(kernel,db,p,row,fence,rollout if row["task_id"] in exposed else None)
            lease = now+lease_seconds*10**9
            db.execute("UPDATE tasks SET state='running', owner=?, fence=?, lease_ns=?,attempts=attempts+1 WHERE tenant=? AND task_id=?",
                       (p.subject, fence, lease, p.tenant, row["task_id"]))
            kernel._event(db, p, "task.claim", {"task_id": row["task_id"], "fence": fence, "lease_ns": lease})
            if rollout is not None and row["task_id"] in exposed:
                record_claim(kernel,db,p,rollout,row["task_id"],fence)
            return {"task_id": row["task_id"], "payload": json.loads(row["payload"]),
                    "fence": fence, "lease_ns": lease}
        return None

def complete(kernel, p, task_id, fence, result, *, failed=False):
    require(p, "agent")
    identifier(task_id)
    integer(fence, 1, 2**31-1)
    if type(failed) is not bool:
        raise Invalid("invalid failure flag")
    data = bounded_text(canonical(result), 32_000)
    with kernel.transaction() as db:
        from .manifest import scope
        scope(kernel,db,p,"task")
        row = db.execute("SELECT * FROM tasks WHERE tenant=? AND task_id=?", (p.tenant, task_id)).fetchone()
        if not row or row["owner"] != p.subject or row["crew"] != p.crew:
            raise Denied("task inaccessible")
        if row["state"] != "running" or row["fence"] != fence or row["lease_ns"] <= kernel.clock():
            raise Conflict("stale task lease")
        if not failed:
            validate_task_evidence(kernel,db,p,row)
            if db.execute("SELECT 1 FROM effect_outbox WHERE tenant=? AND task_id=? AND task_fence=? AND state<>'confirmed' LIMIT 1",(p.tenant,task_id,fence)).fetchone():
                raise Conflict("task has unconfirmed effect intent")
        state = "failed" if failed else "complete"
        db.execute("UPDATE tasks SET state=?,result=?,lease_ns=NULL WHERE tenant=? AND task_id=?",
                   (state, data, p.tenant, task_id))
        from .kernel import digest
        kernel._event(db, p, "task.finish", {"task_id": task_id, "fence": fence, "state": state, "result_digest": digest(result)})
        from .rsi import checkpoint
        checkpoint(kernel,db,p,row["crew"])
        return {"task_id": task_id, "state": state}

def active_lease(kernel,db,p,task_id,fence):
    identifier(task_id)
    integer(fence,1,2**31-1)
    from .manifest import scope
    scope(kernel,db,p,"task")
    row=db.execute("SELECT * FROM tasks WHERE tenant=? AND task_id=?",(p.tenant,task_id)).fetchone()
    if not row or row["owner"]!=p.subject or row["crew"]!=p.crew:
        raise Denied("task inaccessible")
    if row["state"]!="running" or row["fence"]!=fence or row["lease_ns"]<=kernel.clock():
        raise Conflict("stale task lease")
    validate_task_evidence(kernel,db,p,row)
    return row

def renew(kernel,p,task_id,fence,lease_seconds):
    require(p,"agent")
    integer(lease_seconds,1,3600)
    with kernel.transaction() as db:
        row=active_lease(kernel,db,p,task_id,fence)
        expires=max(row["lease_ns"],kernel.clock()+lease_seconds*10**9)
        db.execute("UPDATE tasks SET lease_ns=? WHERE tenant=? AND task_id=?",(expires,p.tenant,task_id))
        kernel._event(db,p,"task.renew",{"task_id":task_id,"fence":fence,"lease_ns":expires})
    return {"task_id":task_id,"fence":fence,"lease_ns":expires}

def cancel(kernel,p,task_id,reason):
    require(p,"admin","orchestrator")
    identifier(task_id)
    bounded_text(reason,512)
    with kernel.transaction() as db:
        row=db.execute("SELECT * FROM tasks WHERE tenant=? AND task_id=?",(p.tenant,task_id)).fetchone()
        if not row or row["state"] not in {"running","queued"}:
            raise Conflict("task cannot be canceled")
        db.execute("UPDATE tasks SET state='canceled',lease_ns=NULL,fence=fence+1 WHERE tenant=? AND task_id=?",
                   (p.tenant,task_id))
        kernel._event(db,p,"task.cancel",{"task_id":task_id,"reason":reason})
        from .rsi import checkpoint
        checkpoint(kernel,db,p,row["crew"])
    return {"task_id":task_id,"state":"canceled"}
