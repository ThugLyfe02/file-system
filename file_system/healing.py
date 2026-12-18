"""Transactional, conservative self-healing and incident evidence.

Only local workflow state is repaired automatically. Ambiguous dispatch is
contained and requires independent human reconciliation, never blindly retried.
"""
import json
from .kernel import canonical,digest,bounded_text,integer
from .policy import require,identifier,Principal,Denied,Conflict,Invalid,IntegrityError

def _incident(kernel,db,p,*,kind,resource,fence,reason,action,details):
    data={"kind":kind,"resource":resource,"fence":fence,"reason":reason,"action":action,"details":details}
    key=digest([kind,resource,fence,reason])
    old=db.execute("SELECT * FROM healing_incidents WHERE tenant=? AND incident_id=?",(p.tenant,key)).fetchone()
    if old:
        if digest(json.loads(old["evidence"]))!=old["evidence_hash"]:
            raise IntegrityError("incident evidence mismatch")
        return key,False
    checksum=digest(data)
    state="contained" if action in {"requeued","failed","fenced","blocked"} else "open"
    db.execute("INSERT INTO healing_incidents VALUES(?,?,?,?,?,?,?,?,?,?,NULL,NULL)",
               (p.tenant,key,kind,resource,fence,reason,state,canonical(data),checksum,kernel.clock()))
    kernel._event(db,p,"healing.incident",{"incident_id":key,"kind":kind,"resource":resource,
                                            "reason":reason,"action":action,"evidence_digest":checksum})
    return key,True

def _dispatches(db,p,row):
    """Use task-bound reserve evidence, including completed and uncertain calls."""
    claim=db.execute("""SELECT seq FROM events WHERE tenant=? AND kind='task.claim'
        AND json_extract(payload,'$.task_id')=? AND json_extract(payload,'$.fence')=? ORDER BY seq DESC LIMIT 1""",
        (p.tenant,row["task_id"],row["fence"])).fetchone()
    # For an owned lease, also conservatively attribute unbound service/model
    # reservations created by that worker after its claim. This can over-contain
    # concurrent work, but prevents unsafe replay when binding is absent.
    after=claim["seq"] if claim else 2**63-1
    events=db.execute("""SELECT seq,kind,payload,digest FROM events WHERE tenant=? AND (
      (kind IN ('service.reserve','effect.reserve') AND json_extract(payload,'$.task_id')=? AND json_extract(payload,'$.fence')=?)
      OR (seq>? AND actor=? AND (
          (kind='service.reserve' AND json_extract(payload,'$.task_id') IS NULL) OR kind='inference.reserve')))
      ORDER BY seq LIMIT 101""",(p.tenant,row["task_id"],row["fence"],after,row["owner"])).fetchall()
    output=[]
    for event in events[:100]:
        payload=json.loads(event["payload"])
        output.append({"kind":{"service.reserve":"calls","effect.reserve":"effect_outbox","inference.reserve":"model_runs"}[event["kind"]],
                       "resource":payload.get("call_id",payload.get("run_id",payload.get("effect_id"))),"event_digest":event["digest"]})
    return output,len(events)>100

def recover_expired(kernel,db,p,*,crew=None,limit=64):
    """Recover expired leases exactly once via conditional update in the caller transaction."""
    sql="SELECT * FROM tasks WHERE tenant=? AND state='running' AND lease_ns<=?"
    args=[p.tenant,kernel.clock()]
    if crew is not None:
        sql+=" AND crew=?"
        args.append(crew)
    rows=db.execute(sql+" ORDER BY lease_ns,task_id LIMIT ?",(*args,limit)).fetchall()
    actions=[]
    for row in rows:
        # Any known task-bound dispatch prevents automatic replay, even if completed.
        dispatches,overflow=_dispatches(db,p,row)
        if dispatches or overflow:
            action="fenced"
            state="blocked"
            reason="expired_after_dispatch"
        elif row["attempts"]>=3:
            action="failed"
            state="failed"
            reason="retry_exhausted"
        else:
            action="requeued"
            state="queued"
            reason="expired_without_bound_dispatch"
        # Preserve final fence for exhausted review evidence; revoke it on other paths.
        fence=row["fence"]+(state!="failed")
        updated=db.execute("""UPDATE tasks SET state=?,lease_ns=NULL,fence=? WHERE tenant=? AND task_id=?
                           AND state='running' AND fence=? AND lease_ns<=?""",
                           (state,fence,p.tenant,row["task_id"],row["fence"],kernel.clock()))
        if updated.rowcount!=1:
            continue
        details={"attempts":row["attempts"],"crew":row["crew"],"dispatches":dispatches,"dispatch_list_truncated":overflow,
                 "new_fence":fence,"state":state}
        incident,_=_incident(kernel,db,p,kind="task",resource=row["task_id"],fence=row["fence"],reason=reason,action=action,details=details)
        if state=="failed":
            kernel._event(db,p,"task.exhausted",{"task_id":row["task_id"],"fence":row["fence"],"incident_id":incident})
        else:
            kernel._event(db,p,"task.recovery",{"task_id":row["task_id"],"fence":fence,"state":state,"incident_id":incident})
        actions.append({"task_id":row["task_id"],"state":state,"incident_id":incident})
    return actions

def _stale(kernel,db,p,row):
    payload=json.loads(row["payload"])
    if not isinstance(payload,dict) or "plan_id" not in payload:
        return False
    refs=payload.get("evidence")
    if not isinstance(refs,list) or len(refs)>20:
        return True
    from .freshness import current
    from .policy import canonical_path
    for ref in refs:
        if not isinstance(ref,dict) or set(ref)!={"path","version","digest"}:
            return True
        try:
            path=canonical_path(ref["path"])
        except Invalid:
            return True
        source=kernel._latest(db,p,path)
        if not source or source["version"]!=ref["version"] or source["digest"]!=ref["digest"] or not current(kernel,db,p,source):
            return True
    return False

class Healing:
    def __init__(self,kernel):
        self.kernel=kernel

    def sweep(self,p,*,limit=64,after=""):
        """One bounded watchdog tick. Safe to rerun after process death or concurrently."""
        require(p,"admin","orchestrator")
        integer(limit,1,128)
        if after:
            identifier(after)
        actions=[]
        with self.kernel.transaction() as db:
            from .rsi import checkpoint
            # Check all live crew epochs first; no expired canary gets a new claim.
            for row in db.execute("SELECT crew FROM rsi_rollouts WHERE tenant=? AND state IN ('canary','promoted')",(p.tenant,)).fetchall():
                checkpoint(self.kernel,db,p,row["crew"])
            from .outbox import sweep as effect_sweep
            actions.extend(effect_sweep(self.kernel,db,p,limit=limit))
            actions.extend(recover_expired(self.kernel,db,p,limit=limit))
            rows=db.execute("""SELECT * FROM tasks WHERE tenant=? AND task_id>? AND state IN ('queued','running')
                              ORDER BY task_id LIMIT ?""",(p.tenant,after,limit+1)).fetchall()
            for row in rows[:limit]:
                dependencies=json.loads(row["dependencies"])
                broken=False
                for dependency in dependencies:
                    parent=db.execute("SELECT state FROM tasks WHERE tenant=? AND task_id=?",(p.tenant,dependency)).fetchone()
                    if not parent or parent["state"] in {"failed","blocked","canceled"}:
                        broken=True
                        break
                stale=_stale(self.kernel,db,p,row)
                reason="failed_dependency" if broken else "stale_plan" if stale else None
                if not reason:
                    continue
                dispatches,overflow=_dispatches(db,p,row)
                next_fence=row["fence"]+1
                db.execute("UPDATE tasks SET state='blocked',lease_ns=NULL,fence=? WHERE tenant=? AND task_id=? AND fence=?",
                           (next_fence,p.tenant,row["task_id"],row["fence"]))
                incident,_=_incident(self.kernel,db,p,kind="task",resource=row["task_id"],fence=row["fence"],reason=reason,
                                      action="fenced" if row["state"]=="running" else "blocked",
                                      details={"crew":row["crew"],"new_fence":next_fence,"dispatches":dispatches,
                                               "dispatch_list_truncated":overflow})
                self.kernel._event(db,p,"task.blocked",{"task_id":row["task_id"],"reason":reason,"incident_id":incident})
                actions.append({"task_id":row["task_id"],"state":"blocked","incident_id":incident})
            # Unknown external effects are never inferred or reset by this watchdog.
            # NOT EXISTS avoids starvation by previously recorded incidents.
            for table,id_col,reserve_kind in (("calls","call_id","service.reserve"),("model_runs","run_id","inference.reserve")):
                records=db.execute(f"""SELECT r.* FROM {table} r WHERE r.tenant=? AND r.state IN ('reserved','indeterminate')
                     AND NOT EXISTS(SELECT 1 FROM healing_incidents h WHERE h.tenant=r.tenant AND h.kind=? AND h.resource=r.{id_col}
                       AND h.reason=r.state) ORDER BY r.{id_col} LIMIT ?""",(p.tenant,table,limit)).fetchall()
                for item in records:
                    event=db.execute(f"""SELECT seq,at_ns,digest FROM events WHERE tenant=? AND kind=?
                              AND json_extract(payload,'$.{id_col}')=? ORDER BY seq DESC LIMIT 1""",
                              (p.tenant,reserve_kind,item[id_col])).fetchone()
                    if item["state"]=="reserved" and event and self.kernel.clock()-event["at_ns"]<300*10**9:
                        continue
                    incident,created=_incident(self.kernel,db,p,kind=table,resource=item[id_col],fence=0,
                        reason=item["state"],action="operator_reconciliation",
                        details={"reserve_digest":event["digest"] if event else None,"request_hash":item["request_hash"]})
                    if created:
                        actions.append({"resource":item[id_col],"state":"escalated","incident_id":incident})
            # Rollout fault can have been introduced by this sweep.
            for row in db.execute("SELECT crew FROM rsi_rollouts WHERE tenant=? AND state IN ('canary','promoted')",(p.tenant,)).fetchall():
                checkpoint(self.kernel,db,p,row["crew"])
        return {"actions":actions,"next_after":rows[limit-1]["task_id"] if len(rows)>limit else None,
                "automatic_external_replays":0}

    def list(self,p,*,after="",limit=64):
        require(p,"admin","reviewer","orchestrator")
        integer(limit,1,128)
        if after and (not isinstance(after,str) or len(after)!=64):
            raise Invalid("invalid incident cursor")
        with self.kernel.transaction(write=False) as db:
            rows=db.execute("SELECT * FROM healing_incidents WHERE tenant=? AND incident_id>? ORDER BY incident_id LIMIT ?",
                            (p.tenant,after,limit+1)).fetchall()
            output=[]
            for row in rows[:limit]:
                evidence=json.loads(row["evidence"])
                if digest(evidence)!=row["evidence_hash"]:
                    raise IntegrityError("incident digest mismatch")
                output.append({"incident_id":row["incident_id"],"kind":row["kind"],"resource":row["resource"],
                               "state":row["state"],"reason":row["reason"],"digest":row["evidence_hash"],
                               "evidence":evidence,"resolution":row["resolution"]})
            return {"items":output,"next_after":rows[limit-1]["incident_id"] if len(rows)>limit else None}

    def verify_recovery(self,p,incident_id,*,evidence_hash):
        """Distinguish confirmed successful recovery from mere containment."""
        require(p,"reviewer","admin")
        if not isinstance(incident_id,str) or len(incident_id)!=64:
            raise Invalid("invalid incident id")
        with self.kernel.transaction() as db:
            row=db.execute("SELECT * FROM healing_incidents WHERE tenant=? AND incident_id=?",(p.tenant,incident_id)).fetchone()
            if not row or row["state"]!="contained" or row["evidence_hash"]!=evidence_hash:
                raise Conflict("incident recovery review mismatch")
            evidence=json.loads(row["evidence"])
            if digest(evidence)!=evidence_hash:
                raise IntegrityError("incident evidence mismatch")
            if row["kind"]!="task" or evidence["action"]!="requeued":
                raise Conflict("incident is containment, not retry recovery")
            origin=db.execute("""SELECT actor FROM events WHERE tenant=? AND kind='healing.incident'
                      AND json_extract(payload,'$.incident_id')=? ORDER BY seq LIMIT 1""",(p.tenant,incident_id)).fetchone()
            task=db.execute("SELECT * FROM tasks WHERE tenant=? AND task_id=?",(p.tenant,row["resource"])).fetchone()
            if not origin or not task or task["state"]!="complete" or task["fence"]<=row["fence"]:
                raise Conflict("successful later fenced completion required")
            if p.subject in {origin["actor"],task["owner"]}:
                raise Denied("independent recovery verification required")
            review=db.execute("SELECT * FROM task_reviews WHERE tenant=? AND task_id=? AND fence=?",
                              (p.tenant,task["task_id"],task["fence"])).fetchone()
            if not review:
                raise Conflict("independently reviewed recovered outcome required")
            metrics=json.loads(review["metrics"])
            if metrics["severity"]!="none" or metrics["quality"]<70 or metrics["governance"]<80 or _stale(self.kernel,db,p,task):
                raise Conflict("recovered outcome failed safety review")
            proof={"task_id":task["task_id"],"old_fence":row["fence"],"new_fence":task["fence"],
                   "review_evidence_digest":digest(json.loads(review["evidence"])),"metrics":metrics}
            db.execute("UPDATE healing_incidents SET state='recovered',reviewer=?,resolution=? WHERE tenant=? AND incident_id=?",
                       (p.subject,canonical(proof),p.tenant,incident_id))
            self.kernel._event(db,p,"healing.recovered",{"incident_id":incident_id,"proof_digest":digest(proof)})
        return {"state":"recovered","proof":proof}

    def close(self,p,incident_id,*,evidence_hash,reason):
        """Close only after actual containment or terminal external-call reconciliation."""
        require(p,"reviewer","admin")
        if not isinstance(incident_id,str) or len(incident_id)!=64:
            raise Invalid("invalid incident id")
        bounded_text(reason,1024)
        with self.kernel.transaction() as db:
            row=db.execute("SELECT * FROM healing_incidents WHERE tenant=? AND incident_id=?",(p.tenant,incident_id)).fetchone()
            if not row or row["state"]=="closed" or row["evidence_hash"]!=evidence_hash:
                raise Conflict("incident review mismatch")
            evidence=json.loads(row["evidence"])
            if digest(evidence)!=evidence_hash:
                raise IntegrityError("incident digest mismatch")
            event=db.execute("""SELECT actor FROM events WHERE tenant=? AND kind='healing.incident'
                       AND json_extract(payload,'$.incident_id')=? ORDER BY seq LIMIT 1""",(p.tenant,incident_id)).fetchone()
            if not event or p.subject==event["actor"]:
                raise Denied("independent incident reviewer required")
            if row["kind"]=="calls":
                call=db.execute("SELECT state FROM calls WHERE tenant=? AND call_id=?",(p.tenant,row["resource"])).fetchone()
                if not call or not (call["state"].startswith("reconciled_") or call["state"]=="complete"):
                    raise Conflict("call requires actual reconciliation")
            elif row["kind"]=="model_runs":
                run=db.execute("SELECT state FROM model_runs WHERE tenant=? AND run_id=?",(p.tenant,row["resource"])).fetchone()
                if not run or run["state"] not in {"complete","reconciled_no_effect","reconciled_abandoned"}:
                    raise Conflict("inference requires actual reconciliation")
            else:
                if evidence["action"]=="requeued" and row["state"]!="recovered":
                    raise Conflict("retry recovery has not been independently verified")
                # Incident closure never restarts a fenced task or recovers its output.
                task=db.execute("SELECT state,fence FROM tasks WHERE tenant=? AND task_id=?",(p.tenant,row["resource"])).fetchone()
                if not task or task["state"]=="running" and task["fence"]==row["fence"]:
                    raise Conflict("task not contained")
                # Task incident with uncertain dispatch needs actual call dispositions.
                if evidence["details"].get("dispatch_list_truncated"):
                    raise Conflict("too many dispatches; retained for manual investigation")
                for ref in evidence["details"].get("dispatches",[]):
                    if ref.get("kind")=="effect_outbox":
                        effect=db.execute("SELECT state FROM effect_outbox WHERE tenant=? AND effect_id=?",(p.tenant,ref["resource"])).fetchone()
                        if not effect or effect["state"] not in {"confirmed","confirmed_stale","sealed"}:
                            raise Conflict("task effect remains unresolved")
                        continue
                    if ref.get("kind")=="model_runs":
                        call=db.execute("SELECT state FROM model_runs WHERE tenant=? AND run_id=?",(p.tenant,ref["resource"])).fetchone()
                    else:
                        call=db.execute("SELECT state FROM calls WHERE tenant=? AND call_id=?",(p.tenant,ref.get("resource",ref.get("call_id")))).fetchone()
                    if not call or call["state"] in {"reserved","indeterminate"}:
                        raise Conflict("task dispatch remains unresolved")
            db.execute("UPDATE healing_incidents SET state='closed',reviewer=?,resolution=? WHERE tenant=? AND incident_id=?",
                       (p.subject,reason,p.tenant,incident_id))
            self.kernel._event(db,p,"healing.close",{"incident_id":incident_id,"evidence_digest":evidence_hash,"reason":reason})
        return {"state":"closed"}

    def attest_worker_stopped(self,p,kind,resource,*,reason):
        """Independent human attestation for ambiguous reservations; no process kill or redispatch."""
        require(p,"admin","reviewer")
        identifier(resource)
        bounded_text(reason,2048)
        if kind not in {"calls","model_runs"}:
            raise Invalid("unknown reservation kind")
        col="call_id" if kind=="calls" else "run_id"
        with self.kernel.transaction() as db:
            row=db.execute(f"SELECT * FROM {kind} WHERE tenant=? AND {col}=?",(p.tenant,resource)).fetchone()
            if not row or row["state"]!="reserved":
                raise Conflict("reserved operation unavailable")
            if row["subject"]==p.subject:
                raise Denied("independent worker shutdown attestation required")
            # Deliberately transition to uncertainty rather than asserting no effect.
            db.execute(f"UPDATE {kind} SET state='indeterminate' WHERE tenant=? AND {col}=?",(p.tenant,resource))
            from .circuit import failure
            failure(self.kernel,db,p,"service" if kind=="calls" else "provider",row["service"] if kind=="calls" else row["provider"],resource)
            self.kernel._event(db,p,"healing.shutdown_attested",{"kind":kind,"resource":resource,"reason":reason})
        return {"state":"indeterminate","replayed":False}

    def reconcile_inference(self,p,run_id,*,outcome,evidence):
        require(p,"admin","reviewer")
        identifier(run_id)
        bounded_text(evidence,2048)
        if outcome not in {"no_effect","abandoned"}:
            raise Invalid("unknown inference disposition")
        with self.kernel.transaction() as db:
            row=db.execute("SELECT * FROM model_runs WHERE tenant=? AND run_id=?",(p.tenant,run_id)).fetchone()
            if not row or row["state"]!="indeterminate":
                raise Conflict("indeterminate inference required")
            if row["subject"]==p.subject:
                raise Denied("independent reconciliation required")
            state="reconciled_"+outcome
            db.execute("UPDATE model_runs SET state=? WHERE tenant=? AND run_id=?",(state,p.tenant,run_id))
            self.kernel._event(db,p,"inference.reconcile",{"run_id":run_id,"state":state,"evidence":evidence})
        return {"state":state,"refunded":False,"replayed":False}
