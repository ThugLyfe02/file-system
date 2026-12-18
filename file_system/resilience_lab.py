"""Hermetic operational recovery drills using the real local kernel.

Only fixed synthetic fixtures are accepted. No user code, URLs, production
database or external adapter is passed to a drill. Results are evidence,
not authorization to execute production remediation.
"""
import json
from pathlib import Path
import tempfile

from .kernel import Kernel,canonical,digest,integer,bounded_text
from .policy import Principal,require,identifier,Denied,Conflict,Invalid,IntegrityError
from .healing import Healing
from .manifest import Registry
from .effect_sink import EffectSink
from .outbox import Outbox,envelope,SERVICE
from .planner import Planner
from .vibe import Performance
from .projection import verify

VERSION="real-kernel-recovery-drill-v1"
CASES=("lease_retry","dependency_failure","stale_evidence","effect_commit_window","effect_seal_window")
MAX_AGE=7*86400*10**9

class _Fixture:
    def __init__(self,path,variant):
        self.now=10**15
        self.kernel=Kernel(Path(path)/"kernel.db",clock=lambda:self.now)
        self.path=Path(path)
        self.lease=2+variant
        self.admin=Principal("drill","admin","admin")
        self.review=Principal("drill","review","reviewer")
        self.worker=Principal("drill","worker","agent","analyze")
        self.manager=Principal("drill","manager","orchestrator","coordinate")
        self.checks={}

    def check(self,key,condition):
        if key in self.checks:
            raise IntegrityError("duplicate drill assertion")
        self.checks[key]=bool(condition)

    def advance(self,seconds):
        self.now+=seconds*10**9

    def submit(self,tid="task",deps=()):
        self.kernel.submit(self.manager,tid,"analyze",{},deps)

    def claim(self):
        return self.kernel.claim(self.worker,lease_seconds=self.lease)

    def status(self,tid="task"):
        return self.kernel.task_status(self.admin,tid)["state"]

    def expired(self):
        self.advance(self.lease+1)
        return Healing(self.kernel).sweep(self.admin)

    def cannot_complete(self,task):
        try:
            self.kernel.complete(self.worker,task["task_id"],task["fence"],{})
        except Conflict:
            return True
        return False

    def effect(self):
        registry=Registry(self.kernel)
        manifest={"apiVersion":"filesys/v1","kind":"Agent","subject":"worker","crew":"analyze",
                  "spec":{"read_prefixes":[],"write_prefixes":[],"services":[SERVICE],"providers":[],"claim_tasks":True}}
        x=registry.propose(self.admin,manifest,expected_version=0)
        registry.activate(self.review,"worker",version=x["version"],manifest_hash=x["digest"])
        self.kernel.assess(self.review,"worker",dict.fromkeys(("quality","reliability","efficiency","governance","collaboration"),95))
        self.kernel.set_budget(self.admin,"worker",2)
        self.submit()
        task=self.claim()
        sink=EffectSink(self.path/"target.db","target",b"synthetic-drill-key-not-for-production-123",clock=self.kernel.clock)
        box=Outbox(self.kernel,sink)
        payload={"record":"synthetic drill"}
        spec=envelope("record","task",task["fence"],"target",payload)
        self.kernel.request_approval(self.worker,"approval",SERVICE,spec)
        self.kernel.decide_approval(self.review,"approval",approve=True,reviewed_payload=spec)
        box.enqueue(self.worker,"record","task",task["fence"],payload,approval_id="approval")
        return task,box,sink

def _retry(f):
    f.submit()
    first=f.claim()
    f.expired()
    f.check("queued_after_expiry",f.status()=="queued")
    second=f.claim()
    f.check("fence_monotonic",second["fence"]>first["fence"])
    f.check("old_worker_rejected",f.cannot_complete(first))
    f.kernel.complete(f.worker,"task",second["fence"],{"synthetic":True})
    Performance(f.kernel).review(f.review,"task",quality=95,governance=95,collaboration=95,
                                  target_seconds=10,evidence="synthetic independent review")
    item=Healing(f.kernel).list(f.admin)["items"][0]
    recovered=Healing(f.kernel).verify_recovery(f.review,item["incident_id"],evidence_hash=item["digest"])
    f.check("independently_verified_recovery",recovered["state"]=="recovered")
    f.check("task_complete",f.status()=="complete")

def _dependency(f):
    f.submit("parent")
    f.submit("child",["parent"])
    f.submit("grandchild",["child"])
    task=f.claim()
    f.kernel.complete(f.worker,"parent",task["fence"],{},failed=True)
    Healing(f.kernel).sweep(f.admin)
    Healing(f.kernel).sweep(f.admin)
    f.check("failed_parent_preserved",f.status("parent")=="failed")
    f.check("child_blocked",f.status("child")=="blocked")
    f.check("grandchild_blocked",f.status("grandchild")=="blocked")
    f.check("no_eligible_claim",f.claim() is None)

def _stale(f):
    k=f.kernel
    path="/company/analyze/source"
    k.put(f.worker,path,"synthetic source",source="drill",expected_version=0)
    k.promote(f.review,path,expected_version=1,reason="synthetic approval")
    planner=Planner(k)
    step={"id":"a","crew":"analyze","objective":"synthetic plan","units":1,"value":1,
          "risk":"read","depends":[],"evidence":[path]}
    x=planner.propose(f.manager,"plan",[step],budget=1)
    planner.approve(f.review,"plan",spec_hash=x["spec_hash"])
    planner.commit(f.manager,"plan",spec_hash=x["spec_hash"])
    task=f.claim()
    k.put(f.worker,path,"new synthetic source",source="drill",expected_version=2)
    f.check("stale_completion_rejected",f.cannot_complete(task))
    Healing(k).sweep(f.admin)
    f.check("stale_task_blocked",f.status("plan-a")=="blocked")
    f.check("no_replay",f.claim() is None)

def _effect(f,commit):
    task,box,sink=f.effect()
    row=box._claim(f.manager,"record",1)
    # Deliberately pause after durable dispatcher admission, before local
    # receipt recording. This emulates the commit gap; no process is killed.
    if commit:
        receipt=sink.apply("drill","record",row["request_hash"],deadline=row["dispatch_until_ns"])
        f.check("target_committed",receipt["body"]["state"]=="applied")
    f.expired()
    f.check("task_contained",f.status()=="blocked")
    f.check("ambiguous_not_replayed",box.status(f.admin,"record")["state"]=="ambiguous")
    reconciled=box.reconcile(f.review,"record",reason="synthetic recovery drill")
    expected="confirmed_stale" if commit else "sealed"
    f.check("terminal_disposition",reconciled["state"]==expected)
    replay=sink.apply("drill","record",row["request_hash"],deadline=f.now+100*10**9)
    f.check("target_tombstone_or_receipt",replay["body"]["state"]==("applied" if commit else "sealed"))
    f.check("stale_task_rejected",f.cannot_complete(task))
    f.check("single_budget_debit",f.kernel.operations(f.admin)["budget_remaining"]==1)

def run_case(case,variant):
    if case not in CASES:
        raise Invalid("unknown recovery drill")
    integer(variant,0,7)
    with tempfile.TemporaryDirectory(prefix="filesys-drill-") as path:
        f=_Fixture(path,variant)
        try:
            if case=="lease_retry":
                _retry(f)
            elif case=="dependency_failure":
                _dependency(f)
            elif case=="stale_evidence":
                _stale(f)
            else:
                _effect(f,case=="effect_commit_window")
            head=f.kernel.verify(f.admin)
            f.check("ledger_and_projection_verified",head["seq"]>0)
            return {"case":case,"variant":variant,"checks":f.checks,"head":head,"passed":all(f.checks.values())}
        except Exception as exc:
            # Failure detail is intentionally limited to exception class;
            # no fixture bodies or arbitrary system information are returned.
            return {"case":case,"variant":variant,"checks":f.checks,"error_type":type(exc).__name__,"passed":False}

def _read(db,p,drill_id):
    row=db.execute("SELECT * FROM recovery_drills WHERE tenant=? AND drill_id=?",(p.tenant,drill_id)).fetchone()
    if not row:
        raise Denied("recovery drill unavailable")
    spec=json.loads(row["spec"]); report=json.loads(row["report"]) if row["report"] else None
    if digest(spec)!=row["spec_hash"] or (report is not None and digest(report)!=row["report_hash"]):
        raise IntegrityError("drill evidence mismatch")
    return row,spec,report

class RecoveryDrill:
    def __init__(self,kernel):
        self.kernel=kernel

    def register(self,p,drill_id,*,variants=3):
        require(p,"admin","orchestrator")
        identifier(drill_id)
        integer(variants,2,8)
        with self.kernel.transaction() as db:
            if db.execute("SELECT 1 FROM recovery_drills WHERE tenant=? AND drill_id=?",(p.tenant,drill_id)).fetchone():
                raise Conflict("drill id exists")
            spec={"version":VERSION,"variants":variants,"cases":list(CASES),"created_ns":self.kernel.clock()}
            checksum=digest(spec)
            db.execute("INSERT INTO recovery_drills VALUES(?,?,?,?,?,'registered',NULL,NULL,NULL)",
                       (p.tenant,drill_id,p.subject,canonical(spec),checksum))
            self.kernel._event(db,p,"drill.register",{"drill_id":drill_id,"spec_digest":checksum})
        return {"state":"registered","digest":checksum,"spec":spec}

    def evaluate(self,p,drill_id,*,spec_hash,reason):
        require(p,"admin","reviewer")
        identifier(drill_id)
        bounded_text(reason,512)
        with self.kernel.transaction(write=False) as db:
            verify(db,p.tenant)
            self.kernel._verify_ledger(db,p.tenant)
            row,spec,_=_read(db,p,drill_id)
            if p.subject==row["author"]:
                raise Denied("separate drill evaluator required")
            if row["state"]!="registered" or row["spec_hash"]!=spec_hash or spec["version"]!=VERSION:
                raise Conflict("drill specification unavailable")
            if not 0<=self.kernel.clock()-spec["created_ns"]<=MAX_AGE:
                raise Conflict("drill registration expired")
        results=[run_case(case,i) for case in spec["cases"] for i in range(spec["variants"])]
        report={"version":VERSION,"spec_digest":spec_hash,"results":results,"passed":all(x["passed"] for x in results),
                "assertions":sum(len(x["checks"]) for x in results),"reason":reason,
                "limitations":"Synthetic isolated local kernel exercises; not production failover or external effect execution."}
        checksum=digest(report)
        state="qualified" if report["passed"] else "rejected"
        with self.kernel.transaction() as db:
            row,current,_=_read(db,p,drill_id)
            if row["state"]!="registered" or row["spec_hash"]!=spec_hash or current!=spec:
                raise Conflict("drill concurrently consumed")
            if not 0<=self.kernel.clock()-spec["created_ns"]<=MAX_AGE:
                raise Conflict("drill expired during evaluation")
            db.execute("UPDATE recovery_drills SET state=?,reviewer=?,report=?,report_hash=? WHERE tenant=? AND drill_id=?",
                       (state,p.subject,canonical(report),checksum,p.tenant,drill_id))
            self.kernel._event(db,p,"drill.evaluate",{"drill_id":drill_id,"state":state,"report_digest":checksum})
        return {"state":state,"report":report,"report_digest":checksum}

    def status(self,p,drill_id):
        require(p,"admin","reviewer","orchestrator")
        identifier(drill_id)
        with self.kernel.transaction(write=False) as db:
            row,spec,report=_read(db,p,drill_id)
            return {"state":row["state"],"spec":spec,"digest":row["spec_hash"],"report":report,"report_digest":row["report_hash"]}

def release_evidence(kernel,db,p,drill_id):
    if drill_id is None:
        return None
    identifier(drill_id)
    row,spec,report=_read(db,p,drill_id)
    if row["state"]!="qualified" or not report or not report["passed"] or spec["version"]!=VERSION or report["spec_digest"]!=row["spec_hash"]:
        raise Conflict("qualified recovery drill required")
    if p.subject in {row["author"],row["reviewer"]}:
        raise Denied("independent release authority required")
    if not 0<=kernel.clock()-spec["created_ns"]<=MAX_AGE:
        raise Conflict("recovery drill expired")
    return {"drill_id":drill_id,"spec_digest":row["spec_hash"],"report_digest":row["report_hash"]}
