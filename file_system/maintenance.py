"""Exact budgeted knowledge review planning with overlap-aware evidence coverage.

A selected review is a recommendation to inspect a path, not a promise that
reviewing it repairs a task. No memory version, lease, or budget is mutated.
"""
import json
from collections import defaultdict

from .kernel import digest, integer, canonical, bounded_text
from .policy import require, authorize, canonical_path, identifier, Invalid, Conflict, Denied, IntegrityError
from .projection import replay, verify
from .decision_trace import _cursor
from .knowledge_survival import _episodes, survival_curve
from .temporal_intelligence import _latest, _fresh, _descendants, _visible

MAX_OPTIONS=16
MAX_TASKS=4096
NS=10**9
VERSION="knowledge-maintenance-v1"


def _inputs(costs,budget):
    integer(budget,0,10**9)
    if not isinstance(costs,dict) or not 1<=len(costs)<=MAX_OPTIONS:
        raise Invalid("one to sixteen distinct path review costs required")
    for path,cost in costs.items():
        canonical_path(path)
        integer(cost,1,10**9)
    return dict(sorted(costs.items()))


def _population(kernel,db,p,cursor,costs):
    state=replay(db,p.tenant,through=cursor["seq"])
    latest=_latest(kernel,state)
    if len(state["tasks"])>MAX_TASKS:
        raise Conflict("task population exceeds complete review analysis bound")
    references=defaultdict(set)
    stale_references=defaultdict(set)
    task_states={}
    for row in state["tasks"].values():
        if row["state"] not in {"queued","running"}:
            continue
        payload=json.loads(row["payload"])
        if not isinstance(payload,dict) or "plan_id" not in payload:
            continue
        refs=payload.get("evidence")
        if not isinstance(refs,list) or len(refs)>20:
            raise IntegrityError("invalid committed task evidence")
        task_states[row["task_id"]]=row["state"]
        for ref in refs:
            if not isinstance(ref,dict) or set(ref)!={"path","version","digest"}:
                raise IntegrityError("invalid committed task reference")
            path=canonical_path(ref["path"])
            if not _visible(p,path):
                continue
            references[path].add(row["task_id"])
            item=latest.get(path)
            if (not item or item["version"]!=ref["version"] or item["digest"]!=ref["digest"]
                    or _fresh(latest,path,cursor["at_ns"])!="current"):
                stale_references[path].add(row["task_id"])
    options=[]
    for path,cost in costs.items():
        authorize(p,path,"read")
        revisions=sorted((r for r in state["memory"].values() if r["path"]==path),key=lambda x:x["version"])
        episodes=_episodes(kernel,db,p,cursor,revisions,path)
        summary=survival_curve(episodes)
        age=next((e["duration_ns"] for e in episodes if e["cause"]=="censored"),None)
        cadence=summary["losses"]>=5 and age is not None and summary["median_ns"] is not None and age>=summary["median_ns"]
        status=_fresh(latest,path,cursor["at_ns"])
        visible_paths={path}|{x for x in _descendants(latest,[path]) if _visible(p,x)}
        exposed=set().union(*(references[x] for x in visible_paths))
        stale=set().union(*(stale_references[x] for x in visible_paths))
        item=latest.get(path)
        reasons=[]
        if status!="current":
            reasons.append("source_not_current")
        if cadence:
            reasons.append("empirical_review_due")
        if stale:
            reasons.append("stale_pinned_task_evidence")
        options.append({"path":path,"cost":cost,"freshness":status,"reasons":reasons,"eligible":bool(reasons),
                        "revision":item["version"] if item else None,"revision_digest":item["digest"] if item else None,
                        "current_age_ns":age,"median_revision_ns":summary["median_ns"],"observed_losses":summary["losses"],
                        "episode_digest":digest(episodes),"visible_related_paths":sorted(visible_paths),
                        "exposed_tasks":sorted(exposed),"stale_tasks":sorted(stale),
                        "running_stale_tasks":sorted(t for t in stale if task_states[t]=="running")})
    return options


def optimize(options,budget):
    """Lexicographic exact coverage with unique task counting.

    Priority: distinct currently running stale task exposure, all stale task
    exposure, all active exposure, count of due reviews, then lower cost.
    Nothing is inferred about repair success or actual business value.
    """
    best=(0,0,0,0,0)
    best_paths=()
    best_coverage=(set(),set(),set())
    leaves=0
    def walk(i,cost,paths,running,stale,exposed):
        nonlocal best,best_paths,best_coverage,leaves
        if i==len(options):
            leaves+=1
            score=(len(running),len(stale),len(exposed),len(paths),-cost)
            if score>best or (score==best and paths<best_paths):
                best,best_paths,best_coverage=score,paths,(running,stale,exposed)
            return
        item=options[i]
        walk(i+1,cost,paths,running,stale,exposed)
        if item["eligible"] and cost+item["cost"]<=budget:
            walk(i+1,cost+item["cost"],paths+(item["path"],),
                 running|set(item["running_stale_tasks"]),stale|set(item["stale_tasks"]),
                 exposed|set(item["exposed_tasks"]))
    walk(0,0,(),set(),set(),set())
    running,stale,exposed=best_coverage
    return {"selected":list(best_paths),"cost":-best[4],"running_stale_tasks":sorted(running),
            "stale_tasks":sorted(stale),"exposed_tasks":sorted(exposed),"review_count":best[3],
            "feasible_subsets":leaves,"method":"exact_lexicographic_unique_coverage","execution":False}


def _preview(kernel,db,p,cursor,costs,budget):
    options=_population(kernel,db,p,cursor,costs)
    return {"version":VERSION,"costs":costs,"budget":budget,"options":options,
            "population_digest":digest(options),"allocation":optimize(options,budget),
            "limitations":"Coverage is review exposure, not repair or prevented loss. Costs are operator estimates."}


def preview(kernel,p,*,costs,budget,through=None):
    require(p,"admin","reviewer","orchestrator")
    costs=_inputs(costs,budget)
    for path in costs:
        authorize(p,path,"read")
    with kernel.transaction(write=False) as db:
        cursor=_cursor(kernel,db,p,through)
        return {"cursor":cursor,**_preview(kernel,db,p,cursor,costs,budget)}


class Maintenance:
    """Digest-reviewed, nonexecuting review portfolio with stale-evidence veto."""
    def __init__(self,kernel):
        self.kernel=kernel

    def propose(self,p,portfolio_id,*,costs,budget):
        require(p,"admin","orchestrator")
        identifier(portfolio_id)
        costs=_inputs(costs,budget)
        for path in costs:
            authorize(p,path,"read")
        with self.kernel.transaction() as db:
            verify(db,p.tenant)
            cursor=_cursor(self.kernel,db,p,None)
            if db.execute("SELECT 1 FROM maintenance_portfolios WHERE tenant=? AND portfolio_id=?",
                          (p.tenant,portfolio_id)).fetchone():
                raise Conflict("maintenance portfolio exists")
            now=self.kernel.clock()
            if now<cursor["at_ns"]:
                raise Conflict("maintenance clock regression")
            spec={"created_ns":now,"cursor":cursor,**_preview(self.kernel,db,p,{**cursor,"at_ns":now},costs,budget)}
            checksum=digest(spec)
            db.execute("INSERT INTO maintenance_portfolios VALUES(?,?,?,?,?,'proposed',NULL,NULL)",
                       (p.tenant,portfolio_id,p.subject,canonical(spec),checksum))
            self.kernel._event(db,p,"maintenance.propose",{"portfolio_id":portfolio_id,"digest":checksum})
        return {"state":"proposed","spec":spec,"digest":checksum}

    def _read(self,db,p,portfolio_id):
        row=db.execute("SELECT * FROM maintenance_portfolios WHERE tenant=? AND portfolio_id=?",
                       (p.tenant,portfolio_id)).fetchone()
        if not row:
            raise Denied("maintenance portfolio unavailable")
        spec=json.loads(row["spec"])
        if digest(spec)!=row["spec_hash"]:
            raise IntegrityError("maintenance specification mismatch")
        for path in spec["costs"]:
            authorize(p,path,"read")
        # A portfolio can include a visible related path that the next reviewer
        # cannot read (e.g. an author's team namespace). Deny rather than leak.
        for option in spec["options"]:
            for path in option["visible_related_paths"]:
                authorize(p,path,"read")
        return row,spec

    def review(self,p,portfolio_id,*,spec_hash,accept,reason):
        require(p,"admin","reviewer")
        identifier(portfolio_id)
        bounded_text(reason,1024)
        if type(accept) is not bool:
            raise Invalid("invalid review decision")
        with self.kernel.transaction() as db:
            verify(db,p.tenant)
            cursor=_cursor(self.kernel,db,p,None)
            row,spec=self._read(db,p,portfolio_id)
            if row["author"]==p.subject:
                raise Denied("independent review required")
            if row["state"]!="proposed" or row["spec_hash"]!=spec_hash:
                raise Conflict("maintenance review mismatch")
            if accept:
                if not 0<=self.kernel.clock()-spec["created_ns"]<=86400*NS:
                    raise Conflict("maintenance evidence expired")
                # Re-evaluate at the latest sealed cursor; age changes alone do
                # not invalidate a review unless cadence/eligibility changes.
                now=self.kernel.clock()
                if now<cursor["at_ns"]:
                    raise Conflict("maintenance clock regression")
                current=_preview(self.kernel,db,p,{**cursor,"at_ns":now},spec["costs"],spec["budget"])
                def stable(options):
                    return [{k:v for k,v in item.items() if k not in {"current_age_ns","episode_digest"}} for item in options]
                if stable(current["options"])!=stable(spec["options"]) or current["allocation"]!=spec["allocation"]:
                    raise Conflict("maintenance evidence changed")
            state="reviewed" if accept else "rejected"
            db.execute("UPDATE maintenance_portfolios SET state=?,reviewer=?,reason=? WHERE tenant=? AND portfolio_id=?",
                       (state,p.subject,reason,p.tenant,portfolio_id))
            self.kernel._event(db,p,"maintenance.review",{"portfolio_id":portfolio_id,"digest":spec_hash,"state":state})
        return {"state":state,"execution":False}

    def status(self,p,portfolio_id):
        require(p,"admin","reviewer","orchestrator")
        identifier(portfolio_id)
        with self.kernel.transaction(write=False) as db:
            self.kernel._verify_ledger(db,p.tenant)
            verify(db,p.tenant)
            row,spec=self._read(db,p,portfolio_id)
            return {"state":row["state"],"spec":spec,"digest":row["spec_hash"],
                    "reviewer":row["reviewer"],"execution":False}
