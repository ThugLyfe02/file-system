"""Reviewable, evidence-linked, budget-constrained workflow proposals.

A proposal is not execution. It must be independently approved and atomically
committed after all cited revisions are rechecked. No arbitrary tool definitions.
"""
import json
from .kernel import canonical,digest,bounded_text,integer
from .policy import require,identifier,canonical_path,authorize,Principal,Invalid,Denied,Conflict,CREWS

MAX_STEPS=32

def _accessible(tenant,crew,path):
    # Personal/team memories are never delegated by a cross-crew planner.
    if path.startswith(("/personal/","/team/","/audit/")):
        raise Denied("non-delegable evidence")
    authorize(Principal(tenant,"plan-worker","agent",crew),path,"read")

def normalize_steps(steps):
    if not isinstance(steps,list) or not 1<=len(steps)<=MAX_STEPS:
        raise Invalid("1..32 proposed steps required")
    known={}
    total=0
    for step in steps:
        if not isinstance(step,dict) or set(step)!={"id","crew","objective","units","value","risk","depends","evidence"}:
            raise Invalid("invalid step schema")
        sid=identifier(step["id"])
        if sid in known or step["crew"] not in CREWS:
            raise Invalid("duplicate step or unknown crew")
        bounded_text(step["objective"],2000)
        integer(step["units"],1,100000)
        integer(step["value"],0,100000)
        if step["risk"] not in {"read","review"}:
            raise Invalid("unsupported risk class")
        deps=step["depends"]
        if not isinstance(deps,list) or len(deps)>MAX_STEPS or any(not isinstance(d,str) for d in deps):
            raise Invalid("invalid dependencies")
        if len(set(deps))!=len(deps) or set(deps)-set(known):
            raise Invalid("dependencies must be earlier proposed steps")
        paths=step["evidence"]
        if not isinstance(paths,list) or len(paths)>20:
            raise Invalid("invalid evidence set")
        for path in paths:
            canonical_path(path)
        if len(set(paths))!=len(paths):
            raise Invalid("duplicate evidence path")
        total+=step["units"]
        known[sid]=step
    return known,total

def select(steps,budget):
    """Deterministic greedy dependency-closure heuristic, not a global optimizer."""
    known,_=normalize_steps(steps)
    integer(budget,1,10**9)
    selected=set()
    used=0
    def closure(sid):
        result=set()
        todo=[sid]
        while todo:
            x=todo.pop()
            if x not in selected and x not in result:
                result.add(x)
                todo.extend(known[x]["depends"])
        return result
    while True:
        options=[]
        for sid in known:
            if sid in selected:
                continue
            group=closure(sid)
            cost=sum(known[i]["units"] for i in group)
            value=sum(known[i]["value"] for i in group)
            if used+cost<=budget and value>0:
                options.append((value/cost,value,-cost,sid,group,cost))
        if not options:
            break
        _,_,_,_,group,cost=max(options,key=lambda x:x[:4])
        selected.update(group)
        used+=cost
    return [s for s in steps if s["id"] in selected],used

class Planner:
    def __init__(self,kernel):
        self.kernel=kernel

    def _check_refs(self,db,p,spec):
        for step in spec["steps"]:
            for item in step["evidence"]:
                path=item["path"]
                authorize(p,path,"read")
                _accessible(p.tenant,step["crew"],path)
                row=self.kernel._latest(db,p,path)
                if not row or row["state"]!="trusted" or row["version"]!=item["version"] or row["digest"]!=item["digest"]:
                    raise Conflict("plan evidence changed")
                if row["expires_ns"] is not None and row["expires_ns"]<=self.kernel.clock():
                    raise Conflict("plan evidence expired")
                from .freshness import current
                if not current(self.kernel,db,p,row):
                    raise Conflict("derived plan evidence stale")

    def propose(self,p,plan_id,steps,*,budget):
        require(p,"admin","orchestrator")
        identifier(plan_id)
        if len(plan_id)>24:
            raise Invalid("plan id too long for deterministic task ids")
        chosen,used=select(steps,budget)
        if not chosen:
            raise Conflict("no affordable useful plan")
        if any(len(s["id"])>32 for s in chosen):
            raise Invalid("step id too long")
        with self.kernel.transaction() as db:
            if db.execute("SELECT 1 FROM plan_runs WHERE tenant=? AND plan_id=?",(p.tenant,plan_id)).fetchone():
                raise Conflict("plan id already exists")
            output=[]
            for step in chosen:
                refs=[]
                for path in step["evidence"]:
                    authorize(p,path,"read")
                    _accessible(p.tenant,step["crew"],path)
                    row=self.kernel._latest(db,p,path)
                    if not row or row["state"]!="trusted" or (row["expires_ns"] is not None and row["expires_ns"]<=self.kernel.clock()):
                        raise Conflict("plan evidence unavailable")
                    from .freshness import current
                    if not current(self.kernel,db,p,row):
                        raise Conflict("derived plan evidence stale")
                    refs.append({"path":path,"version":row["version"],"digest":row["digest"]})
                output.append(step|{"evidence":refs,"task_id":f"{plan_id}-{step['id']}"})
            spec={"plan_id":plan_id,"budget":budget,"planned_units":used,
                  "planned_value":sum(s["value"] for s in chosen),"steps":output,
                  "omitted":[s["id"] for s in steps if s not in chosen],
                  "method":"dependency-closure-density-v1"}
            spec_hash=digest(spec)
            db.execute("INSERT INTO plan_runs VALUES(?,?,?,?,?,'proposed',NULL)",
                       (p.tenant,plan_id,p.subject,canonical(spec),spec_hash))
            self.kernel._event(db,p,"plan.propose",{"plan_id":plan_id,"spec_hash":spec_hash,
                                                  "steps":len(output),"planned_units":used})
        return {"spec":spec,"spec_hash":spec_hash,"state":"proposed"}

    def get(self,p,plan_id):
        require(p,"admin","reviewer","orchestrator")
        identifier(plan_id)
        with self.kernel.transaction(write=False) as db:
            row=db.execute("SELECT * FROM plan_runs WHERE tenant=? AND plan_id=?",(p.tenant,plan_id)).fetchone()
            if not row or (p.role=="orchestrator" and row["creator"]!=p.subject):
                raise Denied("plan unavailable")
            spec=json.loads(row["spec"])
            if digest(spec)!=row["spec_hash"]:
                raise Conflict("plan integrity mismatch")
            self._check_refs(db,p,spec)
            return {"spec":spec,"spec_hash":row["spec_hash"],"state":row["state"]}

    def approve(self,p,plan_id,*,spec_hash):
        require(p,"admin","reviewer")
        identifier(plan_id)
        with self.kernel.transaction() as db:
            row=db.execute("SELECT * FROM plan_runs WHERE tenant=? AND plan_id=?",(p.tenant,plan_id)).fetchone()
            if not row or row["state"]!="proposed" or row["spec_hash"]!=spec_hash:
                raise Conflict("plan or reviewed digest mismatch")
            if row["creator"]==p.subject:
                raise Denied("independent review required")
            spec=json.loads(row["spec"])
            if digest(spec)!=spec_hash:
                raise Conflict("plan integrity mismatch")
            self._check_refs(db,p,spec)
            db.execute("UPDATE plan_runs SET state='approved',reviewer=? WHERE tenant=? AND plan_id=?",
                       (p.subject,p.tenant,plan_id))
            self.kernel._event(db,p,"plan.approve",{"plan_id":plan_id,"spec_hash":spec_hash})
        return {"plan_id":plan_id,"state":"approved"}

    def commit(self,p,plan_id,*,spec_hash):
        require(p,"admin","orchestrator")
        identifier(plan_id)
        with self.kernel.transaction() as db:
            row=db.execute("SELECT * FROM plan_runs WHERE tenant=? AND plan_id=?",(p.tenant,plan_id)).fetchone()
            if not row or row["state"]!="approved" or row["spec_hash"]!=spec_hash:
                raise Conflict("approved plan unavailable")
            if row["creator"]!=p.subject:
                raise Denied("only proposing operator can commit plan")
            spec=json.loads(row["spec"])
            if digest(spec)!=spec_hash:
                raise Conflict("plan integrity mismatch")
            self._check_refs(db,p,spec)
            ids={s["id"]:s["task_id"] for s in spec["steps"]}
            for step in spec["steps"]:
                task_id=step["task_id"]
                if db.execute("SELECT 1 FROM tasks WHERE tenant=? AND task_id=?",(p.tenant,task_id)).fetchone():
                    raise Conflict("plan task id collision")
                deps=[ids[d] for d in step["depends"]]
                payload={"objective":step["objective"],"evidence":step["evidence"],"risk":step["risk"],
                         "plan_id":plan_id,"planned_units":step["units"]}
                db.execute("INSERT INTO tasks(tenant,task_id,crew,payload,dependencies,state) VALUES(?,?,?,?,?,'queued')",
                           (p.tenant,task_id,step["crew"],canonical(payload),canonical(deps)))
                self.kernel._event(db,p,"task.submit",{"task_id":task_id,"crew":step["crew"],"dependencies":deps})
            db.execute("UPDATE plan_runs SET state='committed' WHERE tenant=? AND plan_id=?",(p.tenant,plan_id))
            self.kernel._event(db,p,"plan.commit",{"plan_id":plan_id,"spec_hash":spec_hash,"tasks":list(ids.values())})
        return {"plan_id":plan_id,"state":"committed","tasks":list(ids.values())}
