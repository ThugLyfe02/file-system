"""Bounded, independently governed adaptation of the actual task scheduler.

No dynamic code, policy, credential, budget or service modification. A reviewed
candidate changes only ordering between eligible committed-plan tasks for one crew.
The independent runtime safety gate can always fall back to the original ordering.
"""
import json
from fractions import Fraction
from .kernel import canonical,digest,integer,bounded_text
from .policy import require,identifier,CREWS,Denied,Conflict,Invalid,IntegrityError

DAY=86_400_000_000_000
LIVE=("canary","promoted")
MIN_SAMPLES=3
MAX_CANARY=12
MAX_PROMOTED=100

def live(db,tenant,crew):
    return db.execute("SELECT * FROM rsi_rollouts WHERE tenant=? AND crew=? AND state IN ('canary','promoted')",
                      (tenant,crew)).fetchone()

def _spec(row):
    spec=json.loads(row["spec"])
    if digest(spec)!=row["spec_hash"]:
        raise IntegrityError("rollout specification mismatch")
    return spec

def _experiment(db,p,experiment_id):
    row=db.execute("SELECT * FROM improvement_runs WHERE tenant=? AND experiment_id=?",(p.tenant,experiment_id)).fetchone()
    if not row or row["state"]!="endorsed":
        raise Conflict("endorsed experiment required")
    spec=json.loads(row["spec"])
    report=json.loads(row["report"])
    if digest(spec)!=row["spec_hash"] or digest(report)!=row["report_hash"] or not report["qualified"]:
        raise IntegrityError("experiment evidence mismatch")
    # Only one policy has a reviewed production equivalent today.
    if spec["baseline"]!="fifo" or spec["candidate"]!="density":
        raise Conflict("only FIFO-to-density scheduler adaptation is implemented")
    return row,spec,report

def _plan_step(db,p,row,*,cache=None):
    """Use independently approved metadata; optional cache is transaction-local.

    Each plan is parsed and hash-verified once per scan, but every materialized
    task is still checked against its own reviewed payload.
    """
    payload=json.loads(row["payload"])
    if not isinstance(payload,dict) or not isinstance(payload.get("plan_id"),str):
        return None
    key=(p.tenant,payload["plan_id"])
    if cache is not None and key in cache:
        steps=cache[key]
    else:
        plan=db.execute("SELECT * FROM plan_runs WHERE tenant=? AND plan_id=? AND state='committed'",key).fetchone()
        steps={}
        if plan:
            spec=json.loads(plan["spec"])
            if digest(spec)!=plan["spec_hash"]:
                raise IntegrityError("plan digest mismatch")
            for step in spec["steps"]:
                step_key=(step["task_id"],step["crew"])
                if step_key in steps:
                    raise IntegrityError("duplicate committed task step")
                steps[step_key]=step
        if cache is not None:
            cache[key]=steps
    step=steps.get((row["task_id"],row["crew"]))
    if step is None:
        return None
    expected={"objective":step["objective"],"evidence":step["evidence"],"risk":step["risk"],
              "plan_id":payload["plan_id"],"planned_units":step["units"]}
    if expected!=payload:
        raise IntegrityError("materialized task differs from reviewed plan")
    return step

def _review_metrics(db,p,row):
    review=db.execute("SELECT * FROM task_reviews WHERE tenant=? AND task_id=? AND fence=?",
                      (p.tenant,row["task_id"],row["fence"])).fetchone()
    if not review:
        return None
    metrics=json.loads(review["metrics"])
    return metrics,review["reviewer"],digest(json.loads(review["evidence"]))

def _baseline(kernel,db,p,crew):
    """Pin recent factual, non-rollout reviewed plan outcomes; no baseline cherry-picking."""
    rows=db.execute("""SELECT t.* FROM tasks t JOIN task_reviews r ON t.tenant=r.tenant
       AND t.task_id=r.task_id AND t.fence=r.fence WHERE t.tenant=? AND t.crew=?
       AND t.state IN ('complete','failed') AND r.observed_ns>? AND r.observed_ns<=?
       AND NOT EXISTS(SELECT 1 FROM rsi_observations o WHERE o.tenant=t.tenant AND o.task_id=t.task_id)
       ORDER BY r.observed_ns DESC,t.task_id LIMIT 100""",(p.tenant,crew,kernel.clock()-30*DAY,kernel.clock())).fetchall()
    observations=[]
    for row in rows:
        if _plan_step(db,p,row) is None:
            continue
        metrics,reviewer,evidence=_review_metrics(db,p,row)
        observations.append({"task_id":row["task_id"],"fence":row["fence"],"metrics":metrics,"evidence_digest":evidence})
        if len(observations)==12:
            break
    if len(observations)<MIN_SAMPLES:
        raise Conflict("at least three recent independently reviewed baseline plan tasks required")
    means={k:sum(x["metrics"][k] for x in observations)/len(observations)
           for k in ("quality","reliability","governance","efficiency")}
    if means["governance"]<80 or any(x["metrics"]["severity"]!="none" for x in observations):
        raise Conflict("baseline governance requires remediation before experimentation")
    return {"observations":observations,"means":means}

def _observe(kernel,db,p,row):
    spec=_spec(row)
    samples=db.execute("""SELECT * FROM rsi_observations WHERE tenant=? AND rollout_id=?
                          ORDER BY claimed_ns,task_id,fence""",(p.tenant,row["rollout_id"])).fetchall()
    result={"canary_claims":0,"promoted_claims":0,"complete":0,"reviewed":0,"pending":0,"faults":[],"metrics":[]}
    for item in samples:
        stage=item["stage"]
        result[stage+"_claims"]+=1
        task=db.execute("SELECT * FROM tasks WHERE tenant=? AND task_id=?",(p.tenant,item["task_id"])).fetchone()
        if not task or task["fence"]!=item["fence"]:
            result["faults"].append({"task":item["task_id"],"reason":"fence_changed"})
            continue
        hold=db.execute("SELECT state FROM agent_holds WHERE tenant=? AND subject=?",(p.tenant,task["owner"])).fetchone()
        if hold and hold["state"]=="held":
            result["faults"].append({"task":item["task_id"],"reason":"worker_held"})
        from .healing import _stale
        if _stale(kernel,db,p,task):
            result["faults"].append({"task":item["task_id"],"reason":"stale_evidence"})
        if task["state"] in {"failed","blocked","canceled"}:
            result["faults"].append({"task":item["task_id"],"reason":"terminal_"+task["state"]})
            continue
        if task["state"]=="running":
            if task["lease_ns"]<=kernel.clock():
                result["faults"].append({"task":item["task_id"],"reason":"lease_expired"})
            else:
                result["pending"]+=1
            continue
        if task["state"]!="complete":
            result["faults"].append({"task":item["task_id"],"reason":"unexpected_state"})
            continue
        result["complete"]+=1
        review=_review_metrics(db,p,task)
        if review is None:
            result["pending"]+=1
            continue
        metrics,reviewer,evidence=review
        result["reviewed"]+=1
        result["metrics"].append({"task":item["task_id"],"stage":stage,"fence":item["fence"],
                                  "metrics":metrics,"reviewer":reviewer,"evidence_digest":evidence})
        if metrics["severity"]!="none" or metrics["governance"]<80 or metrics["quality"]<70:
            result["faults"].append({"task":item["task_id"],"reason":"outcome_guardrail"})
    if result["metrics"]:
        result["means"]={k:sum(x["metrics"][k] for x in result["metrics"])/len(result["metrics"])
                         for k in ("quality","reliability","governance","efficiency")}
    else:
        result["means"]={}
    # Do not let a strong historical batch mask a new bad stage.
    for stage in LIVE:
        batch=[x["metrics"] for x in result["metrics"] if x["stage"]==stage]
        if len(batch)>=MIN_SAMPLES:
            for k in ("quality","reliability","governance","efficiency"):
                if sum(x[k] for x in batch)/len(batch)<spec["baseline"]["means"][k]-5:
                    result["faults"].append({"stage":stage,"reason":k+"_regression"})
    return result

def rollback(kernel,db,p,row,reason,observation=None):
    if row["state"] not in LIVE:
        return False
    db.execute("UPDATE rsi_rollouts SET state='rolled_back',reason=? WHERE tenant=? AND rollout_id=?",
               (reason,p.tenant,row["rollout_id"]))
    kernel._event(db,p,"rsi.rollback",{"rollout_id":row["rollout_id"],"reason":reason,
                                       "observation_digest":digest(observation) if observation is not None else None,
                                       "fallback":"fifo"})
    return True

def checkpoint(kernel,db,p,crew):
    """In-transaction watchdog. Never returns a candidate after a safety violation."""
    row=live(db,p.tenant,crew)
    if not row:
        return None
    spec=_spec(row)
    observed=_observe(kernel,db,p,row)
    if observed["faults"]:
        rollback(kernel,db,p,row,"guardrail",observed)
        return None
    if kernel.clock()>=row["expires_ns"]:
        rollback(kernel,db,p,row,"epoch_expired",observed)
        return None
    if row["state"]=="promoted" and observed["promoted_claims"]>=spec["promoted_claims"] and not observed["pending"]:
        db.execute("UPDATE rsi_rollouts SET state='completed',reason='bounded_epoch_complete' WHERE tenant=? AND rollout_id=?",
                   (p.tenant,row["rollout_id"]))
        kernel._event(db,p,"rsi.epoch_complete",{"rollout_id":row["rollout_id"],"observations_digest":digest(observed),"fallback":"fifo"})
        return None
    return row,observed

def order_candidates(kernel,db,p,rows):
    """Keep non-plan task slots and retries unchanged; reorder eligible new plan rows."""
    checked=checkpoint(kernel,db,p,p.crew)
    if not checked:
        return rows,None,set()
    row,observed=checked
    spec=_spec(row)
    stage=row["state"]
    cap=spec["canary_claims"] if stage=="canary" else spec["promoted_claims"]
    if observed[stage+"_claims"]>=cap or observed["pending"]>=spec["max_pending"]:
        return rows,None,set()
    options=[]
    positions=[]
    cache={}
    for index,task in enumerate(rows):
        if task["state"]!="queued" or task["attempts"]!=0:
            continue
        step=_plan_step(db,p,task,cache=cache)
        if step:
            positions.append(index)
            options.append((task,step))
    # No effect on non-plan positions, and no claims counted for unmanaged tasks.
    ordered=list(rows)
    options.sort(key=lambda pair:(-Fraction(pair[1]["value"],pair[1]["units"]),pair[0]["task_id"]))
    for index,(task,_) in zip(positions,options):
        ordered[index]=task
    return ordered,row,{task["task_id"] for task,_ in options}

def record_claim(kernel,db,p,rollout,task_id,fence):
    db.execute("INSERT INTO rsi_observations VALUES(?,?,?,?,?,?)",
               (p.tenant,rollout["rollout_id"],task_id,fence,rollout["state"],kernel.clock()))
    kernel._event(db,p,"rsi.exposure",{"rollout_id":rollout["rollout_id"],"task_id":task_id,"fence":fence,"stage":rollout["state"]})

class RSI:
    def __init__(self,kernel):
        self.kernel=kernel

    def start(self,p,rollout_id,experiment_id,crew,*,canary_claims=3,promoted_claims=20,max_pending=1,ttl_seconds=3600,predecessor=None,qualification_id=None,drill_id=None,lineage_review_id=None):
        require(p,"admin")
        identifier(rollout_id)
        identifier(experiment_id)
        if crew not in CREWS:
            raise Invalid("invalid crew")
        integer(canary_claims,MIN_SAMPLES,MAX_CANARY)
        integer(promoted_claims,MIN_SAMPLES,MAX_PROMOTED)
        integer(max_pending,1,3)
        integer(ttl_seconds,60,86400)
        if predecessor is not None:
            identifier(predecessor)
        with self.kernel.transaction() as db:
            exp,_,_=_experiment(db,p,experiment_id)
            if p.subject in {exp["author"],exp["reviewer"]}:
                raise Denied("independent rollout authority required")
            if live(db,p.tenant,crew):
                raise Conflict("crew already has a live rollout")
            if db.execute("SELECT 1 FROM rsi_rollouts WHERE tenant=? AND (rollout_id=? OR experiment_id=?)",
                          (p.tenant,rollout_id,experiment_id)).fetchone():
                raise Conflict("rollout or experiment already consumed")
            previous=db.execute("SELECT * FROM rsi_rollouts WHERE tenant=? AND crew=? ORDER BY generation DESC LIMIT 1",(p.tenant,crew)).fetchone()
            if previous and predecessor!=previous["rollout_id"]:
                raise Conflict("latest rollout predecessor required")
            if not previous and predecessor is not None:
                raise Conflict("predecessor unavailable")
            generation=previous["generation"]+1 if previous else 1
            from .qualification import release_evidence
            qualification=release_evidence(self.kernel,db,p,experiment_id,qualification_id)
            from .resilience_lab import release_evidence as drill_evidence
            drill=drill_evidence(self.kernel,db,p,drill_id)
            baseline=_baseline(self.kernel,db,p,crew)
            from .lineage import release_evidence as lineage_evidence
            lineage=lineage_evidence(self.kernel,db,p,previous,lineage_review_id,baseline)
            predecessor_evidence=None
            if previous:
                previous_spec=_spec(previous)
                if baseline["observations"][0]["evidence_digest"]==previous_spec["baseline"]["observations"][0]["evidence_digest"]:
                    raise Conflict("recursive generation requires new baseline outcome evidence")
                predecessor_evidence=lineage["terminal_digest"] if lineage else digest({"spec":previous["spec_hash"],"state":previous["state"],
                                             "observations":_observe(self.kernel,db,p,previous)})
            spec={"experiment_id":experiment_id,"experiment_digest":exp["spec_hash"],"report_digest":exp["report_hash"],
                  "baseline":baseline,"candidate":"density","qualification":qualification,"recovery_drill":drill,"lineage_review":lineage,"canary_claims":canary_claims,
                  "promoted_claims":promoted_claims,"max_pending":max_pending,"predecessor":predecessor,"predecessor_evidence":predecessor_evidence}
            checksum=digest(spec)
            now=self.kernel.clock()
            db.execute("INSERT INTO rsi_rollouts VALUES(?,?,?,?,?,?,?,'canary',?,?,NULL,NULL)",
                       (p.tenant,rollout_id,crew,generation,experiment_id,canonical(spec),checksum, p.subject,now+ttl_seconds*10**9))
            self.kernel._event(db,p,"rsi.start",{"rollout_id":rollout_id,"crew":crew,"generation":generation,"digest":checksum})
        return {"rollout_id":rollout_id,"state":"canary","generation":generation,"digest":checksum,"baseline":baseline}

    def status(self,p,rollout_id):
        require(p,"admin","reviewer","orchestrator")
        identifier(rollout_id)
        with self.kernel.transaction(write=False) as db:
            row=db.execute("SELECT * FROM rsi_rollouts WHERE tenant=? AND rollout_id=?",(p.tenant,rollout_id)).fetchone()
            if not row:
                raise Denied("rollout unavailable")
            observed=_observe(self.kernel,db,p,row)
            observation_digest=digest(observed)
            return {"rollout_id":rollout_id,"state":row["state"],"generation":row["generation"],
                    "digest":row["spec_hash"],"spec":_spec(row),"observations":observed,"observation_digest":observation_digest,
                    "reason":row["reason"],"expires_ns":row["expires_ns"]}

    def promote(self,p,rollout_id,*,spec_hash,observation_hash):
        require(p,"admin","reviewer")
        identifier(rollout_id)
        # No exception after rollback inside the transaction: persist fail-closed transition.
        with self.kernel.transaction() as db:
            row=db.execute("SELECT * FROM rsi_rollouts WHERE tenant=? AND rollout_id=?",(p.tenant,rollout_id)).fetchone()
            if not row or row["state"]!="canary" or row["spec_hash"]!=spec_hash:
                raise Conflict("canary review mismatch")
            exp,_,_=_experiment(db,p,row["experiment_id"])
            if p.subject in {row["author"],exp["author"],exp["reviewer"]}:
                raise Denied("separate promotion authority required")
            checked=checkpoint(self.kernel,db,p,row["crew"])
            if checked is None:
                return {"state":"rolled_back"}
            _,observed=checked
            spec=_spec(row)
            if digest(observed)!=observation_hash:
                raise Conflict("observation review mismatch")
            if observed["canary_claims"]!=spec["canary_claims"] or observed["pending"] or observed["reviewed"]!=spec["canary_claims"]:
                raise Conflict("complete independently reviewed canary sample required")
            if any(x["reviewer"]==row["author"] for x in observed["metrics"]):
                raise Denied("rollout author cannot assess promotion evidence")
            db.execute("UPDATE rsi_rollouts SET state='promoted',reviewer=? WHERE tenant=? AND rollout_id=?",
                       (p.subject,p.tenant,rollout_id))
            self.kernel._event(db,p,"rsi.promote",{"rollout_id":rollout_id,"observation_digest":observation_hash,
                                                  "maximum_claims":spec["promoted_claims"]})
        return {"state":"promoted","maximum_claims":spec["promoted_claims"]}

    def stop(self,p,rollout_id,*,reason):
        require(p,"admin","reviewer")
        identifier(rollout_id)
        bounded_text(reason,1024)
        with self.kernel.transaction() as db:
            row=db.execute("SELECT * FROM rsi_rollouts WHERE tenant=? AND rollout_id=?",(p.tenant,rollout_id)).fetchone()
            if not row or not rollback(self.kernel,db,p,row,reason):
                raise Conflict("live rollout unavailable")
        return {"state":"rolled_back"}
