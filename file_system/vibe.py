"""Document-driven strategic intake, independently reviewed task performance and crew rollups.

Scores are decision support; persistent holds are enforced independently of trust.
No live billing or automatic payment actions.
"""
import json
from .kernel import bounded_text,integer,canonical,digest
from .policy import require,identifier,trust_score,Invalid,Denied,Conflict
from .manifest import latest

DAY=24*3600*10**9
WINDOW=30*DAY
DIMENSIONS=("quality","reliability","efficiency","governance","collaboration")

def strategic_intake(*,strategic_value,relevance,impact,confidence,effort,friction,governance_pass=True):
    for value in (strategic_value,relevance,impact,effort,friction):
        integer(value,1,5)
    integer(confidence,0,100)
    if type(governance_pass) is not bool:
        raise Invalid("governance gate must be boolean")
    score=(strategic_value+relevance+impact)/15*(confidence/100)*((6-effort)/5)*((6-friction)/5)*100
    return {"vsi":round(score,4) if governance_pass else 0.0,
            "eligible":governance_pass,"method":"strategic-intake-v1",
            "note":"Intake prioritization only; never authorization."}

class Performance:
    def __init__(self,kernel):
        self.kernel=kernel

    def review(self,p,task_id,*,quality,governance,collaboration,target_seconds,severity="none",evidence):
        require(p,"admin","reviewer")
        identifier(task_id)
        for value in (quality,governance,collaboration):
            integer(value,0,100)
        integer(target_seconds,1,86400)
        bounded_text(evidence,2048)
        if severity not in {"none","minor","critical"}:
            raise Invalid("invalid review severity")
        with self.kernel.transaction() as db:
            task=db.execute("SELECT * FROM tasks WHERE tenant=? AND task_id=?",(p.tenant,task_id)).fetchone()
            if not task or task["state"] not in {"complete","failed"} or not task["owner"]:
                raise Conflict("terminal task with accountable worker required")
            if task["owner"]==p.subject:
                raise Denied("independent task assessment required")
            fence=task["fence"]
            if db.execute("SELECT 1 FROM task_reviews WHERE tenant=? AND task_id=? AND fence=?",
                          (p.tenant,task_id,fence)).fetchone():
                raise Conflict("task outcome already assessed")
            claim=db.execute("""SELECT at_ns,digest FROM events WHERE tenant=? AND kind='task.claim'
              AND json_extract(payload,'$.task_id')=? AND json_extract(payload,'$.fence')=?
              ORDER BY seq DESC LIMIT 1""",(p.tenant,task_id,fence)).fetchone()
            finish=db.execute("""SELECT at_ns,digest FROM events WHERE tenant=? AND kind IN ('task.finish','task.exhausted')
              AND json_extract(payload,'$.task_id')=? ORDER BY seq DESC LIMIT 1""",(p.tenant,task_id)).fetchone()
            if not claim or not finish or finish["at_ns"]<claim["at_ns"] or finish["at_ns"]>self.kernel.clock():
                raise Conflict("missing or inconsistent task timing evidence")
            elapsed=max(1,finish["at_ns"]-claim["at_ns"])
            success=task["state"]=="complete"
            efficiency=min(100,round(100*target_seconds*10**9/elapsed)) if success else 0
            metrics={"quality":quality,"reliability":100 if success else 0,"efficiency":efficiency,
                     "governance":governance,"collaboration":collaboration,"severity":severity}
            facts={"rationale":evidence,"claim_digest":claim["digest"],"finish_digest":finish["digest"],
                   "elapsed_ns":elapsed,"target_seconds":target_seconds,"result_digest":digest(json.loads(task["result"])) if task["result"] else None}
            db.execute("INSERT INTO task_reviews VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (p.tenant,task_id,fence,task["owner"],task["crew"],p.subject,finish["at_ns"],
                        canonical(metrics),int(severity=="critical"),canonical(facts)))
            self.kernel._event(db,p,"performance.review",{"task_id":task_id,"fence":fence,"subject":task["owner"],
                                                          "metrics":metrics,"evidence_digest":digest(facts)})
            recent=db.execute("""SELECT COUNT(*) FROM task_reviews WHERE tenant=? AND subject=?
              AND observed_ns>? AND json_extract(metrics,'$.severity') IN ('minor','critical')""",
              (p.tenant,task["owner"],self.kernel.clock()-DAY)).fetchone()[0]
            if severity=="critical" or governance<70 or recent>=3:
                self._hold(db,p,task["owner"],"critical_or_governance_circuit_breaker")
            from .rsi import checkpoint
            checkpoint(self.kernel,db,p,task["crew"])
            return {"task_id":task_id,"subject":task["owner"],"metrics":metrics,"elapsed_ns":elapsed,
                    "circuit_breaker":severity=="critical" or governance<70 or recent>=3}

    def _hold(self,db,p,subject,reason):
        existing=db.execute("SELECT state FROM agent_holds WHERE tenant=? AND subject=?",(p.tenant,subject)).fetchone()
        if existing and existing["state"]=="held":
            return
        db.execute("""INSERT INTO agent_holds VALUES(?,?,'held',?,?,?)
          ON CONFLICT(tenant,subject) DO UPDATE SET state='held',actor=excluded.actor,
          reason=excluded.reason,updated_ns=excluded.updated_ns""",
          (p.tenant,subject,p.subject,reason,self.kernel.clock()))
        self.kernel._event(db,p,"agent.hold",{"subject":subject,"reason":reason})

    def hold(self,p,subject,*,reason):
        require(p,"admin","reviewer")
        identifier(subject)
        bounded_text(reason,512)
        if subject==p.subject:
            raise Denied("independent hold required")
        with self.kernel.transaction() as db:
            self._hold(db,p,subject,reason)
        return {"subject":subject,"state":"held"}

    def release(self,p,subject,*,reason):
        require(p,"admin")
        identifier(subject)
        bounded_text(reason,1024)
        with self.kernel.transaction() as db:
            row=db.execute("SELECT * FROM agent_holds WHERE tenant=? AND subject=?",(p.tenant,subject)).fetchone()
            if not row or row["state"]!="held":
                raise Conflict("agent not held")
            if p.subject in {subject,row["actor"]}:
                raise Denied("separate remediation authority required")
            db.execute("UPDATE agent_holds SET state='released',actor=?,reason=?,updated_ns=? WHERE tenant=? AND subject=?",
                       (p.subject,reason,self.kernel.clock(),p.tenant,subject))
            # Releasing a hold does not restore previous trust automatically.
            db.execute("INSERT INTO trust VALUES(?,?,0,1,?) ON CONFLICT(tenant,subject) DO UPDATE SET score=0,level=1,updated_ns=excluded.updated_ns",
                       (p.tenant,subject,self.kernel.clock()))
            self.kernel._event(db,p,"agent.hold.release",{"subject":subject,"reason":reason})
        return {"subject":subject,"state":"released","trust_reset":True}

    def _assessment(self,db,p,subject):
        now=self.kernel.clock()
        since=now-WINDOW
        rows=db.execute("SELECT * FROM task_reviews WHERE tenant=? AND subject=? AND observed_ns>? AND observed_ns<=?",
                        (p.tenant,subject,since,now)).fetchall()
        # Count terminal tasks from finish/exhaust events and current task assignment.
        terminal=db.execute("""SELECT COUNT(DISTINCT t.task_id) FROM tasks t JOIN events e
            ON e.tenant=t.tenant AND json_extract(e.payload,'$.task_id')=t.task_id
            WHERE t.tenant=? AND t.owner=? AND t.state IN ('complete','failed')
            AND e.kind IN ('task.finish','task.exhausted') AND e.at_ns>? AND e.at_ns<=?""",
            (p.tenant,subject,since,now)).fetchone()[0]
        hold=db.execute("SELECT state FROM agent_holds WHERE tenant=? AND subject=?",(p.tenant,subject)).fetchone()
        held=bool(hold and hold["state"]=="held")
        metrics={name:round(sum(json.loads(row["metrics"])[name] for row in rows)/len(rows)) if rows else 0 for name in DIMENSIONS}
        critical=any(row["critical"] for row in rows)
        qualified=len(rows)>=3 and terminal==len(rows) and not held
        score,level=trust_score(metrics,critical or held)
        return {"subject":subject,"score":score if qualified else 0,"level":level if qualified else 1,
                "metrics":metrics,"reviewed":len(rows),"terminal_tasks":terminal,"qualified":qualified,
                "held":held,"window_days":30}

    def refresh(self,p,subject):
        require(p,"admin","reviewer")
        identifier(subject)
        if p.subject==subject:
            raise Denied("independent scoring required")
        with self.kernel.transaction() as db:
            result=self._assessment(db,p,subject)
            if result["qualified"] and result["score"]<60:
                self._hold(db,p,subject,"evidence_derived_score_below_60")
                result=self._assessment(db,p,subject)
            db.execute("""INSERT INTO trust VALUES(?,?,?,?,?)
              ON CONFLICT(tenant,subject) DO UPDATE SET score=excluded.score,level=excluded.level,updated_ns=excluded.updated_ns""",
              (p.tenant,subject,result["score"],result["level"],self.kernel.clock()))
            self.kernel._event(db,p,"performance.refresh",result)
        return result

    def rollup(self,p):
        require(p,"admin","reviewer","orchestrator")
        with self.kernel.transaction(write=False) as db:
            subjects={}
            for row in db.execute("SELECT DISTINCT subject FROM agent_manifests WHERE tenant=?",(p.tenant,)):
                m=latest(db,p.tenant,row["subject"])
                subjects[row["subject"]]=json.loads(m["manifest"])["crew"]
            for row in db.execute("SELECT subject,crew FROM task_reviews WHERE tenant=? ORDER BY observed_ns",(p.tenant,)):
                subjects.setdefault(row["subject"],row["crew"])
            crews={}
            for subject,crew in sorted(subjects.items()):
                crews.setdefault(crew,[]).append(self._assessment(db,p,subject))
            result={}
            for crew,agents in crews.items():
                result[crew]={"agents":len(agents),"qualified":sum(x["qualified"] for x in agents),
                              "held":sum(x["held"] for x in agents),
                              "score":round(sum(x["score"] for x in agents)/len(agents),2),"members":agents}
            total=sum(x["agents"] for x in result.values())
            score=round(sum(x["score"]*x["agents"] for x in result.values())/total,2) if total else 0
            return {"crews":result,"tenant_score":score,"agents":total,
                    "qualified":sum(x["qualified"] for x in result.values()),
                    "held":sum(x["held"] for x in result.values()),
                    "method":"equal-agent-weight, unqualified agents score zero; no live billing"}


def require_current_evidence(kernel,db,p,minimum_level):
    """Strict tenants cannot reuse a qualification after review coverage changes."""
    if not db.execute("SELECT 1 FROM tenant_enforcement WHERE tenant=?",(p.tenant,)).fetchone():
        return
    observed=Performance(kernel)._assessment(db,p,p.subject)
    if not observed["qualified"] or observed["score"]<60 or observed["level"]<minimum_level:
        raise Denied("current performance qualification required")
