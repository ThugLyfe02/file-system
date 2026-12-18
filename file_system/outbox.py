"""Durable effects with independent admission, fenced dispatch and target receipts.

No arbitrary external adapter or URL. The local sink is a separate commit domain;
its terminal idempotency receipt resolves the crash-after-target-commit window.
"""
import json
from pathlib import Path
from .kernel import canonical,digest,integer,bounded_text
from .policy import require,identifier,Principal,Denied,Conflict,Invalid,IntegrityError
from .manifest import scope,latest
from .workflow import active_lease
from .vibe import require_current_evidence
from .approvals import consume
from .effect_sink import EffectSink

SERVICE="effect-local"
CREWS=frozenset({"analyze","operate","oversight"})
TERMINAL={"confirmed","confirmed_stale","sealed"}

def envelope(effect_id,task_id,fence,sink_id,payload):
    for value in (effect_id,task_id,sink_id):
        identifier(value)
    integer(fence,1,2**31-1)
    bounded_text(canonical(payload),16000)
    return {"effect_id":effect_id,"task_id":task_id,"fence":fence,"sink":sink_id,"payload":payload}

def _authority(kernel,db,agent,task_id,fence,manifest_hash=None):
    if agent.crew not in CREWS:
        raise Denied("effect crew denied")
    manifest=latest(db,agent.tenant,agent.subject)
    if not manifest or manifest["state"]!="active":
        raise Denied("explicit active manifest required for effects")
    scope(kernel,db,agent,"service",SERVICE)
    if manifest_hash is not None and digest([manifest["version"],manifest["manifest_hash"]])!=manifest_hash:
        raise Denied("effect authority revision changed")
    task=active_lease(kernel,db,agent,task_id,fence)
    score=db.execute("SELECT * FROM trust WHERE tenant=? AND subject=?",(agent.tenant,agent.subject)).fetchone()
    if not score or score["score"]<78 or score["level"]<3 or not 0<=kernel.clock()-score["updated_ns"]<=86400*10**9:
        raise Denied("current level-three trust required")
    require_current_evidence(kernel,db,agent,3)
    return task,manifest

def _read(db,p,effect_id):
    row=db.execute("SELECT * FROM effect_outbox WHERE tenant=? AND effect_id=?",(p.tenant,effect_id)).fetchone()
    if not row or p.role=="agent" and row["subject"]!=p.subject:
        raise Denied("effect unavailable")
    spec=json.loads(row["spec"])
    if digest(spec)!=row["request_hash"]:
        raise IntegrityError("effect request digest mismatch")
    if (spec["effect_id"],spec["task_id"],spec["fence"],spec["sink"])!=(row["effect_id"],row["task_id"],row["task_fence"],row["sink"]):
        raise IntegrityError("effect request binding mismatch")
    return row,spec

class Outbox:
    def __init__(self,kernel,sink):
        if not isinstance(sink,EffectSink) or Path(kernel.database).resolve()==Path(sink.path):
            raise Invalid("separate local effect sink required")
        self.kernel=kernel
        self.sink=sink

    def enqueue(self,p,effect_id,task_id,fence,payload,*,approval_id,ttl_seconds=60):
        require(p,"agent")
        integer(ttl_seconds,1,300)
        spec=envelope(effect_id,task_id,fence,self.sink.id,payload)
        request_hash=digest(spec)
        with self.kernel.transaction() as db:
            task,manifest=_authority(self.kernel,db,p,task_id,fence)
            row=db.execute("SELECT * FROM effect_outbox WHERE tenant=? AND effect_id=?",(p.tenant,effect_id)).fetchone()
            if row:
                if (row["subject"],row["request_hash"],row["key_id"])!=(p.subject,request_hash,self.sink.key_id):
                    raise Conflict("idempotency key bound to different intent")
                _read(db,p,effect_id)
                return {"effect_id":effect_id,"state":row["state"],"replayed":True}
            approval=db.execute("SELECT expires_ns FROM approvals WHERE tenant=? AND approval_id=?",(p.tenant,approval_id)).fetchone()
            consume(self.kernel,db,p,approval_id,SERVICE,request_hash)
            deadline=min(task["lease_ns"],approval["expires_ns"],self.kernel.clock()+ttl_seconds*10**9)
            debit=db.execute("UPDATE budgets SET remaining=remaining-1 WHERE tenant=? AND subject=? AND remaining>=1",(p.tenant,p.subject))
            if debit.rowcount!=1:
                raise Denied("insufficient budget")
            db.execute("""INSERT INTO effect_outbox VALUES(?,?,?,?,?,?,?,?,?,?,?,'queued',0,NULL,NULL,NULL,NULL,?)""",
                       (p.tenant,effect_id,p.subject,p.crew,task_id,fence,self.sink.id,self.sink.key_id,canonical(spec),
                        request_hash,digest([manifest["version"],manifest["manifest_hash"]]),deadline))
            self.kernel._event(db,p,"effect.reserve",{"effect_id":effect_id,"task_id":task_id,"fence":fence,
                                                       "request_hash":request_hash,"deadline":deadline,"approval_id":approval_id,"units":1})
        return {"effect_id":effect_id,"state":"queued","replayed":False,"deadline_ns":deadline}

    def status(self,p,effect_id):
        require(p,"agent","admin","reviewer","orchestrator")
        identifier(effect_id)
        with self.kernel.transaction(write=False) as db:
            row,_=_read(db,p,effect_id)
            if p.role=="agent":
                scope(self.kernel,db,p,"service",SERVICE)
            receipt=json.loads(row["receipt"]) if row["receipt"] else None
            if receipt:
                self.sink.verify(receipt,p.tenant,effect_id,row["request_hash"])
            return {"effect_id":effect_id,"state":row["state"],"request_hash":row["request_hash"],"dispatch_fence":row["dispatch_fence"],
                    "deadline_ns":row["deadline_ns"],"receipt":receipt}

    def _target(self,row):
        if (row["sink"],row["key_id"])!=(self.sink.id,self.sink.key_id):
            raise IntegrityError("configured sink differs from approved effect target")

    def _claim(self,p,effect_id,lease_seconds):
        with self.kernel.transaction() as db:
            row,_=_read(db,p,effect_id)
            self._target(row)
            if row["state"]!="queued":
                raise Conflict("effect is not dispatchable")
            if row["subject"]==p.subject:
                raise Denied("independent dispatcher required")
            agent=Principal(p.tenant,row["subject"],"agent",row["crew"])
            try:
                _authority(self.kernel,db,agent,row["task_id"],row["task_fence"],row["manifest_hash"])
                if self.kernel.clock()>=row["deadline_ns"]:
                    raise Conflict("effect authorization expired")
            except (Denied,Conflict):
                db.execute("UPDATE effect_outbox SET state='ambiguous',reason='pre_dispatch_authority_lost' WHERE tenant=? AND effect_id=?",(p.tenant,effect_id))
                self.kernel._event(db,p,"effect.contain",{"effect_id":effect_id,"reason":"pre_dispatch_authority_lost"})
                return None
            fence=row["dispatch_fence"]+1
            expires=min(row["deadline_ns"],self.kernel.clock()+lease_seconds*10**9)
            db.execute("""UPDATE effect_outbox SET state='dispatching',dispatch_fence=?,dispatcher=?,dispatch_until_ns=?
                          WHERE tenant=? AND effect_id=? AND state='queued'""",(fence,p.subject,expires,p.tenant,effect_id))
            self.kernel._event(db,p,"effect.dispatch",{"effect_id":effect_id,"dispatch_fence":fence,"expires_ns":expires})
            return dict(row)|{"dispatch_fence":fence,"dispatch_until_ns":expires}

    def dispatch(self,p,effect_id,*,lease_seconds=30):
        require(p,"admin","orchestrator")
        identifier(effect_id)
        integer(lease_seconds,1,120)
        row=self._claim(p,effect_id,lease_seconds)
        if row is None:
            return {"state":"ambiguous","reason":"authority_lost","effect_id":effect_id}
        try:
            receipt=self.sink.apply(p.tenant,effect_id,row["request_hash"],deadline=row["dispatch_until_ns"])
            return self._finish(p,effect_id,receipt,dispatch_fence=row["dispatch_fence"])
        except Exception:
            # No automatic second dispatch; a target receipt may already exist.
            with self.kernel.transaction() as db:
                changed=db.execute("""UPDATE effect_outbox SET state='ambiguous',reason='dispatch_uncertain'
                    WHERE tenant=? AND effect_id=? AND state='dispatching' AND dispatch_fence=?""",(p.tenant,effect_id,row["dispatch_fence"]))
                if changed.rowcount:
                    self.kernel._event(db,p,"effect.ambiguous",{"effect_id":effect_id,"dispatch_fence":row["dispatch_fence"]})
            raise Conflict("effect outcome uncertain; reconcile target receipt") from None

    def _finish(self,p,effect_id,receipt,*,dispatch_fence=None):
        with self.kernel.transaction() as db:
            row,_=_read(db,p,effect_id)
            self._target(row)
            body=self.sink.verify(receipt,p.tenant,effect_id,row["request_hash"])
            if row["state"] in TERMINAL:
                if canonical(receipt)!=row["receipt"]:
                    raise IntegrityError("terminal effect receipt conflict")
                return {"effect_id":effect_id,"state":row["state"],"replayed":True}
            if dispatch_fence is not None and (row["state"]!="dispatching" or row["dispatch_fence"]!=dispatch_fence or row["dispatcher"]!=p.subject):
                raise Conflict("stale dispatcher")
            if body["state"]=="sealed":
                state="sealed"
            else:
                if row["dispatch_until_ns"] is None or body["at_ns"]>=row["dispatch_until_ns"]:
                    raise IntegrityError("applied receipt outside dispatch authorization")
                state="confirmed"
                agent=Principal(p.tenant,row["subject"],"agent",row["crew"])
                try:
                    _authority(self.kernel,db,agent,row["task_id"],row["task_fence"],row["manifest_hash"])
                    if self.kernel.clock()>=row["deadline_ns"]:
                        raise Conflict("effect expired")
                except (Denied,Conflict):
                    # Keep positive effect evidence, never misrepresent late confirmation as authorized success.
                    state="confirmed_stale"
            db.execute("UPDATE effect_outbox SET state=?,receipt=?,reason=NULL WHERE tenant=? AND effect_id=?",
                       (state,canonical(receipt),p.tenant,effect_id))
            self.kernel._event(db,p,"effect.terminal",{"effect_id":effect_id,"state":state,"receipt_digest":digest(receipt)})
        return {"effect_id":effect_id,"state":state,"replayed":False}

    def reconcile(self,p,effect_id,*,reason):
        require(p,"admin","reviewer")
        identifier(effect_id)
        bounded_text(reason,1024)
        with self.kernel.transaction(write=False) as db:
            row,_=_read(db,p,effect_id)
            self._target(row)
            if p.subject in {row["subject"],row["dispatcher"]}:
                raise Denied("independent reconciliation required")
            if row["state"]=="dispatching" and self.kernel.clock()<row["dispatch_until_ns"]:
                raise Conflict("dispatch lease still active")
            if row["state"] in TERMINAL:
                return {"effect_id":effect_id,"state":row["state"],"replayed":True}
            if row["state"]=="queued":
                raise Conflict("queued effect must be contained before reconciliation")
        # Atomic target seal races safely with a delayed apply: whichever commits
        # first determines the only possible terminal receipt.
        receipt=self.sink.seal(p.tenant,effect_id,row["request_hash"])
        result=self._finish(p,effect_id,receipt)
        with self.kernel.transaction() as db:
            self.kernel._event(db,p,"effect.reconciled",{"effect_id":effect_id,"state":result["state"],"reason":reason})
        return result

    def contain(self,p,effect_id,*,reason):
        require(p,"admin","reviewer","orchestrator")
        identifier(effect_id)
        bounded_text(reason,1024)
        with self.kernel.transaction() as db:
            row,_=_read(db,p,effect_id)
            if row["state"]!="queued":
                raise Conflict("only undispatched intent may be contained")
            db.execute("UPDATE effect_outbox SET state='ambiguous',reason=? WHERE tenant=? AND effect_id=?",(reason,p.tenant,effect_id))
            self.kernel._event(db,p,"effect.contain",{"effect_id":effect_id,"reason":reason})
        return {"state":"ambiguous"}

def sweep(kernel,db,p,*,limit=64):
    rows=db.execute("""SELECT * FROM effect_outbox WHERE tenant=? AND
        ((state='queued' AND deadline_ns<=?) OR (state='dispatching' AND dispatch_until_ns<=?))
        ORDER BY deadline_ns,effect_id LIMIT ?""",(p.tenant,kernel.clock(),kernel.clock(),limit)).fetchall()
    for row in rows:
        db.execute("UPDATE effect_outbox SET state='ambiguous',reason='watchdog_expired' WHERE tenant=? AND effect_id=?",
                   (p.tenant,row["effect_id"]))
        kernel._event(db,p,"effect.contain",{"effect_id":row["effect_id"],"reason":"watchdog_expired"})
    return [{"effect_id":row["effect_id"],"state":"ambiguous"} for row in rows]
