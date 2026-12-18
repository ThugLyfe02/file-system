"""Sealed-cursor intelligence debt inventory and longitudinal reconciliation.

Debt is a set of evidence gaps, not a weighted score hiding trade-offs.
No task, review, budget, policy, or memory can be modified by this module.
"""
from collections import Counter, defaultdict
import json

from .kernel import digest, integer
from .policy import require, authorize, canonical_path, CREWS, Invalid, Conflict, IntegrityError
from .projection import replay
from .decision_trace import _cursor
from .temporal_intelligence import _latest, _fresh, _visible

VERSION = "intelligence-debt-v1"
MAX_ROWS = 12000
MAX_ITEMS = 8192
NS = 10**9


def _inventory(kernel, p, state, cursor, crew):
    tables = ("tasks","memory","task_reviews","rsi_rollouts","lineage_reviews",
              "healing_incidents","effect_outbox","forecast_batches","fitness_studies")
    if sum(len(state[name]) for name in tables)>MAX_ROWS:
        raise Conflict("debt population exceeds complete analysis bound")
    latest = _latest(kernel,state)
    items = {}
    population = Counter()
    def fits(name):
        return crew is None or crew == name
    def add(kind, resource, scope, priority, evidence, *, identity=None):
        if not fits(scope):
            return
        key = digest([kind,resource,identity])
        if key in items:
            raise IntegrityError("duplicate debt identity")
        items[key] = {"id":key,"kind":kind,"resource":resource,"crew":scope,
                      "priority":priority,"evidence":evidence,"evidence_digest":digest(evidence)}
        if len(items)>MAX_ITEMS:
            raise Conflict("debt item population exceeds complete analysis bound")
    for path,row in sorted(latest.items()):
        # An explicit crew filter cannot reliably attribute shared or personal
        # paths to a crew. Tenant-wide visible memory debt only.
        if crew is not None or not _visible(p,path):
            continue
        population["visible_memory"] += 1
        freshness = _fresh(latest,path,cursor["at_ns"])
        if freshness!="current":
            add("knowledge_not_current",path,None,"review",
                {"revision":row["version"],"digest":row["digest"],"freshness":freshness})
    for task in state["tasks"].values():
        name=task["crew"]
        if not fits(name):
            continue
        population["tasks"] += 1
        key=(p.tenant,task["task_id"],task["fence"])
        if task["state"] in {"complete","failed"} and task["owner"]:
            population["reviewable_terminal_tasks"]+=1
            if key not in state["task_reviews"]:
                add("missing_task_review",task["task_id"],name,"review",
                    {"state":task["state"],"fence":task["fence"]},identity=task["fence"])
        if task["state"]=="running" and task["lease_ns"]<=cursor["at_ns"]:
            add("expired_lease",task["task_id"],name,"containment",
                {"fence":task["fence"],"lease_ns":task["lease_ns"]},identity=task["fence"])
        if task["state"] not in {"queued","running"}:
            continue
        payload=json.loads(task["payload"])
        if not isinstance(payload,dict) or "plan_id" not in payload:
            continue
        refs=payload.get("evidence")
        if not isinstance(refs,list) or len(refs)>20:
            raise IntegrityError("invalid committed task evidence")
        visible=0
        for ref in refs:
            if not isinstance(ref,dict) or set(ref)!={"path","version","digest"}:
                raise IntegrityError("invalid committed task reference")
            path=canonical_path(ref["path"])
            if not _visible(p,path):
                continue
            visible+=1
            source=latest.get(path)
            freshness=_fresh(latest,path,cursor["at_ns"])
            if not source or source["version"]!=ref["version"] or source["digest"]!=ref["digest"]:
                freshness="pinned_revision_changed"
            if freshness!="current":
                add("stale_plan_reference",task["task_id"],name,
                    "containment" if task["state"]=="running" else "review",
                    {"fence":task["fence"],"path":path,"pinned_digest":ref["digest"],"freshness":freshness},
                    identity=[task["fence"],path])
        population["visible_plan_references"]+=visible
    retros={r["rollout_id"]:r for r in state["lineage_reviews"].values()}
    for row in state["rsi_rollouts"].values():
        if not fits(row["crew"]) or row["state"] not in {"completed","rolled_back"}:
            continue
        population["terminal_rollouts"]+=1
        retrospective=retros.get(row["rollout_id"])
        if not retrospective or retrospective["state"]!="reviewed":
            add("missing_accepted_retrospective",row["rollout_id"],row["crew"],"review",
                {"generation":row["generation"],"state":row["state"],
                 "review_state":retrospective["state"] if retrospective else None})
    for row in state["healing_incidents"].values():
        evidence=json.loads(row["evidence"])
        if digest(evidence)!=row["evidence_hash"]:
            raise IntegrityError("incident evidence mismatch")
        name=evidence["details"].get("crew")
        if not fits(name):
            continue
        population["incidents"]+=1
        if row["state"] in {"open","contained"}:
            add("unresolved_incident",row["incident_id"],name,"containment",
                {"state":row["state"],"reason":row["reason"],"digest":row["evidence_hash"]})
    for row in state["effect_outbox"].values():
        if not fits(row["crew"]):
            continue
        population["effects"]+=1
        if row["state"] in {"ambiguous","confirmed_stale"}:
            # confirmed_stale is reconciled target outcome, not necessarily
            # usable task output. Keep the distinction explicit.
            add("effect_requires_attention",row["effect_id"],row["crew"],
                "containment" if row["state"]=="ambiguous" else "review",
                {"state":row["state"],"task_fence":row["task_fence"],"request_hash":row["request_hash"]})
    for row in state["forecast_batches"].values():
        if not fits(row["crew"]):
            continue
        population["forecast_batches"]+=1
        if row["state"]=="pending" and row["due_ns"]<=cursor["at_ns"]:
            add("overdue_forecast_settlement",row["batch_id"],row["crew"],"research",
                {"due_ns":row["due_ns"],"spec_digest":row["spec_hash"]})
    for row in state["fitness_studies"].values():
        if not fits(row["crew"]):
            continue
        population["fitness_studies"]+=1
        spec=json.loads(row["spec"])
        if digest(spec)!=row["spec_hash"]:
            raise IntegrityError("fitness study spec mismatch")
        if row["state"]=="registered" and spec["end_ns"]<=cursor["at_ns"]:
            add("overdue_fitness_evaluation",row["study_id"],row["crew"],"research",
                {"end_ns":spec["end_ns"],"spec_digest":row["spec_hash"]})
    return items,dict(population)


def _scope(crew,limit):
    if crew is not None and crew not in CREWS:
        raise Invalid("invalid crew")
    integer(limit,1,256)


def _summary(items):
    return {"total":len(items),"by_kind":dict(Counter(i["kind"] for i in items.values())),
            "by_priority":dict(Counter(i["priority"] for i in items.values()))}


def _at(kernel,db,p,through,crew):
    cursor=_cursor(kernel,db,p,through)
    state=replay(db,p.tenant,through=cursor["seq"])
    items,population=_inventory(kernel,p,state,cursor,crew)
    return cursor,items,population


def inspect(kernel,p,*,through=None,crew=None,limit=128):
    require(p,"admin","reviewer","orchestrator")
    _scope(crew,limit)
    with kernel.transaction(write=False) as db:
        cursor,items,population=_at(kernel,db,p,through,crew)
        ordering={"containment":0,"review":1,"research":2}
        records=sorted(items.values(),key=lambda x:(ordering[x["priority"]],x["id"]))
        return {"version":VERSION,"cursor":cursor,"crew":crew,"population":population,
                **_summary(items),"items":records[:limit],"truncated":len(records)>limit,
                "inventory_digest":digest(items),"execution":False,
                "limitations":"Visible scoped evidence gaps at sealed time; no assumed monetary loss or remediation."}


def compare(kernel,p,*,before,after,crew=None,limit=128):
    require(p,"admin","reviewer","orchestrator")
    _scope(crew,limit)
    with kernel.transaction(write=False) as db:
        a,x,oldpop=_at(kernel,db,p,before,crew)
        b,y,newpop=_at(kernel,db,p,after,crew)
        if a["seq"]>=b["seq"] or a["at_ns"]>b["at_ns"]:
            raise Conflict("ordered sealed cursors required")
        previous=a["at_ns"]
        for event in db.execute("SELECT at_ns FROM events WHERE tenant=? AND seq>? AND seq<=? ORDER BY seq",
                                (p.tenant,a["seq"],b["seq"])):
            if event["at_ns"]<previous:
                raise Conflict("clock regression inside comparison")
            previous=event["at_ns"]
        opened=set(y)-set(x)
        absent=set(x)-set(y)
        retained=set(x)&set(y)
        changed={k for k in retained if x[k]["evidence_digest"]!=y[k]["evidence_digest"]}
        classes={"new":opened,"no_longer_observed":absent,"retained":retained,"changed":changed}
        return {"version":VERSION,"before":a,"after":b,"crew":crew,
                "baseline":{**_summary(x),"population":oldpop},"candidate":{**_summary(y),"population":newpop},
                "transitions":{name:{"count":len(keys),"ids":sorted(keys)[:limit],"truncated":len(keys)>limit}
                               for name,keys in classes.items()},
                "transition_digest":digest({k:sorted(v) for k,v in classes.items()}),
                "execution":False,"limitations":"Disappearance is not verified resolution; a task may leave the eligible population."}


def triage(kernel,p,*,costs,budget,crew=None,through=None,limit=128):
    """Exact lexicographic allocation of indivisible evidence investigations.

    Costs are explicitly operator-estimated per item. All items within a tier
    have equal ordinal utility, so cheapest-first maximizes the tier count
    and leaves maximal capacity for lower tiers. This is not a repair planner.
    """
    require(p,"admin","reviewer","orchestrator")
    _scope(crew,limit)
    integer(budget,0,10**9)
    kinds={"knowledge_not_current","missing_task_review","expired_lease",
           "stale_plan_reference","missing_accepted_retrospective","unresolved_incident",
           "effect_requires_attention","overdue_forecast_settlement","overdue_fitness_evaluation"}
    if not isinstance(costs,dict) or set(costs)-kinds:
        raise Invalid("invalid debt effort categories")
    for value in costs.values():
        integer(value,1,10**9)
    with kernel.transaction(write=False) as db:
        cursor,items,population=_at(kernel,db,p,through,crew)
        missing={x["kind"] for x in items.values()}-set(costs)
        if missing:
            raise Invalid("effort estimate required for every observed debt category")
        tier={"containment":0,"review":1,"research":2}
        ordered=sorted(items.values(),key=lambda x:(tier[x["priority"]],costs[x["kind"]],x["id"]))
        selected=[]
        deferred=[]
        remaining=budget
        for item in ordered:
            cost=costs[item["kind"]]
            entry={"id":item["id"],"kind":item["kind"],"priority":item["priority"],"cost":cost,
                   "evidence_digest":item["evidence_digest"]}
            if cost<=remaining:
                remaining-=cost
                selected.append(entry)
            else:
                deferred.append(entry)
        return {"version":VERSION,"cursor":cursor,"crew":crew,"population":population,
                "budget":budget,"estimated_cost":budget-remaining,"remaining":remaining,
                "selected_count":len(selected),"deferred_count":len(deferred),
                "selected_by_priority":dict(Counter(x["priority"] for x in selected)),
                "deferred_by_priority":dict(Counter(x["priority"] for x in deferred)),
                "selected":selected[:limit],"deferred":deferred[:limit],
                "selected_truncated":len(selected)>limit,"deferred_truncated":len(deferred)>limit,
                "inventory_digest":digest(items),"allocation_digest":digest({"selected":selected,"deferred":deferred}),
                "method":"exact_lexicographic_tier_count_then_minimum_cost",
                "execution":False,"limitations":"Operator-estimated investigation effort; no repair authority or guaranteed impact. Multiple debt items may concern one task."}
