"""Independent target crash windows, suite release gates and witnessed rebuilds."""
import concurrent.futures
import copy
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from file_system import Kernel,Principal,Conflict,Denied,Invalid,IntegrityError
from file_system.effect_sink import EffectSink
from file_system.outbox import Outbox,envelope,SERVICE
from file_system.manifest import Registry
from file_system.healing import Healing
from file_system.gateway import Gateway,local_services
from file_system.qualification import Qualification,validate_cases,evaluate_suite,release_evidence
from file_system.restore import rebuild
from file_system.invariant_lab import verify_model
from file_system.kernel import digest
import test_phase6
from test_phase6 import scenario

KEY=b"k"*32

class Effects(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/"kernel.db"
        self.target=Path(folder.name)/"target.db"
        self.now=10**15
        self.k=Kernel(self.path,clock=lambda:self.now)
        self.admin=Principal("alpha","admin","admin")
        self.reviewer=Principal("alpha","reviewer","reviewer")
        self.agent=Principal("alpha","worker","agent","analyze")
        self.manager=Principal("alpha","manager","orchestrator","coordinate")
        self.sink=EffectSink(self.target,"target",KEY,clock=self.k.clock)
        self.box=Outbox(self.k,self.sink)
        self.registry=Registry(self.k)
        self.manifest={"apiVersion":"filesys/v1","kind":"Agent","subject":"worker","crew":"analyze",
                       "spec":{"read_prefixes":[],"write_prefixes":[],"services":[SERVICE],"providers":[],"claim_tasks":True}}
        self.activate()
        self.k.assess(self.reviewer,"worker",dict.fromkeys(("quality","reliability","efficiency","governance","collaboration"),95))
        self.k.set_budget(self.admin,"worker",3)
        self.k.submit(self.manager,"task","analyze",{})
        self.task=self.k.claim(self.agent,lease_seconds=120)
        self.payload={"operation":"record","value":7}

    def activate(self,version=0):
        x=self.registry.propose(self.admin,self.manifest,expected_version=version)
        self.registry.activate(self.reviewer,"worker",version=x["version"],manifest_hash=x["digest"])

    def approval(self,effect="e",approval="a"):
        spec=envelope(effect,"task",self.task["fence"],"target",self.payload)
        self.k.request_approval(self.agent,approval,SERVICE,spec)
        self.k.decide_approval(self.reviewer,approval,approve=True,reviewed_payload=spec)

    def enqueue(self,effect="e",approval="a"):
        self.approval(effect,approval)
        return self.box.enqueue(self.agent,effect,"task",self.task["fence"],self.payload,approval_id=approval)

    def status(self,effect="e"):
        return self.box.status(self.admin,effect)

    def test_positive_receipt_and_exactly_one_debit(self):
        self.enqueue()
        self.assertTrue(self.box.enqueue(self.agent,"e","task",self.task["fence"],self.payload,approval_id="a")["replayed"])
        with self.assertRaises(Conflict):
            self.k.complete(self.agent,"task",self.task["fence"],{})
        self.assertEqual(self.box.dispatch(self.manager,"e")["state"],"confirmed")
        self.assertEqual(self.status()["receipt"]["body"]["state"],"applied")
        self.k.complete(self.agent,"task",self.task["fence"],{})
        self.assertEqual(self.k.operations(self.admin)["budget_remaining"],2)
        self.assertEqual(self.k.operations(self.admin)["effects"],{"confirmed":1})
        self.k.verify(self.admin)

    def test_approval_changed_payload_and_budget_rollback(self):
        self.approval()
        with self.assertRaises(Denied):
            self.box.enqueue(self.agent,"e","task",self.task["fence"],{"value":9},approval_id="a")
        self.k.set_budget(self.admin,"worker",0)
        with self.assertRaises(Denied):
            self.box.enqueue(self.agent,"e","task",self.task["fence"],self.payload,approval_id="a")
        self.k.set_budget(self.admin,"worker",1)
        self.box.enqueue(self.agent,"e","task",self.task["fence"],self.payload,approval_id="a")
        self.assertEqual(self.k.operations(self.admin)["budget_remaining"],0)
        self.k.verify(self.admin)

    def test_target_idempotency_immutable_and_authentication(self):
        self.enqueue()
        self.box.dispatch(self.manager,"e")
        status=self.status()
        receipt=status["receipt"]
        self.assertEqual(self.sink.seal("alpha","e",status["request_hash"]),receipt)
        with self.assertRaises(Conflict):
            self.sink.apply("alpha","e","0"*64,deadline=self.now+100)
        forged=copy.deepcopy(receipt)
        forged["body"]["state"]="sealed"
        with self.assertRaises(IntegrityError):
            self.sink.verify(forged,"alpha","e",status["request_hash"])
        with self.assertRaises(IntegrityError):
            EffectSink(self.target,"target",b"q"*32,clock=self.k.clock)

    def test_cross_tenant_and_role_isolation(self):
        self.enqueue()
        with self.assertRaises(Denied):
            self.box.status(Principal("beta","admin","admin"),"e")
        with self.assertRaises(Denied):
            self.box.dispatch(self.agent,"e")
        with self.assertRaises(Denied):
            self.box.dispatch(self.reviewer,"e")
        with self.assertRaises(Denied):
            self.box.status(Principal("alpha","another","agent","analyze"),"e")
        with self.assertRaises(Denied):
            Gateway(self.k,local_services()).invoke(self.agent,"call",SERVICE,self.payload)

    def test_crash_after_target_commit(self):
        self.enqueue()
        code="""import os,sys
from file_system import Kernel,Principal
from file_system.effect_sink import EffectSink
from file_system.outbox import Outbox
k=Kernel(sys.argv[1],clock=lambda:int(sys.argv[3]))
s=EffectSink(sys.argv[2],"target",b"k"*32,clock=k.clock)
original=s.apply
def crash(*args,**kwargs):
    original(*args,**kwargs)
    os._exit(42)
s.apply=crash
Outbox(k,s).dispatch(Principal("alpha","manager","orchestrator","coordinate"),"e",lease_seconds=1)
"""
        proc=subprocess.run([sys.executable,"-c",code,str(self.path),str(self.target),str(self.now)],timeout=15)
        self.assertEqual(proc.returncode,42)
        self.assertEqual(self.status()["state"],"dispatching")
        with self.assertRaises(Conflict):
            self.box.reconcile(self.reviewer,"e",reason="too early")
        self.now+=2*10**9
        self.assertEqual(self.box.reconcile(self.reviewer,"e",reason="recover committed receipt")["state"],"confirmed")
        with sqlite3.connect(self.target) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0],1)
        self.k.verify(self.admin)

    def test_crash_before_apply_tombstone_fences_late_worker(self):
        self.enqueue()
        row=self.box._claim(self.manager,"e",1)
        self.now+=2*10**9
        with self.assertRaises(Denied):
            self.box.reconcile(Principal("alpha","manager","admin"),"e",reason="self review")
        self.assertEqual(self.box.reconcile(self.reviewer,"e",reason="seal uncertain target")["state"],"sealed")
        receipt=self.sink.apply("alpha","e",row["request_hash"],deadline=row["dispatch_until_ns"])
        self.assertEqual(receipt["body"]["state"],"sealed")
        with self.assertRaises(Conflict):
            self.k.complete(self.agent,"task",self.task["fence"],{})
        self.k.verify(self.admin)

    def test_authority_lost_between_commit_domains(self):
        self.enqueue()
        original=self.sink.apply
        def revoke(*args,**kwargs):
            receipt=original(*args,**kwargs)
            self.registry.propose(self.admin,self.manifest,expected_version=1)
            return receipt
        self.sink.apply=revoke
        self.assertEqual(self.box.dispatch(self.manager,"e")["state"],"confirmed_stale")
        self.k.verify(self.admin)

    def test_manifest_revision_contained_before_dispatch(self):
        self.enqueue()
        self.activate(1)
        self.assertEqual(self.box.dispatch(self.manager,"e")["state"],"ambiguous")
        self.assertEqual(self.box.reconcile(self.reviewer,"e",reason="changed authority")["state"],"sealed")
        self.k.verify(self.admin)

    def test_watchdog_does_not_replay_effect_bound_task(self):
        self.enqueue()
        self.now+=121*10**9
        Healing(self.k).sweep(self.admin)
        self.assertEqual(self.k.task_status(self.admin,"task")["state"],"blocked")
        self.assertEqual(self.status()["state"],"ambiguous")
        self.assertEqual(self.box.reconcile(self.reviewer,"e",reason="seal expired")["state"],"sealed")
        self.k.verify(self.admin)

    def test_target_apply_seal_race(self):
        for i in range(12):
            effect=f"race-{i}"
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                a=pool.submit(self.sink.apply,"alpha",effect,"1"*64,deadline=self.now+10)
                b=pool.submit(self.sink.seal,"alpha",effect,"1"*64)
                self.assertEqual(a.result(),b.result())
        with sqlite3.connect(self.target) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0],12)

    def test_dispatch_race_only_one_claim(self):
        self.enqueue()
        def run():
            try:
                return self.box.dispatch(self.manager,"e")["state"]
            except Conflict:
                return "conflict"
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(lambda _:run(),range(2))),["confirmed","conflict"])
        self.k.verify(self.admin)

    def test_witnessed_rebuild_repairs_materialized_corruption(self):
        self.enqueue()
        self.box.dispatch(self.manager,"e")
        checkpoint=self.k.checkpoint(self.admin,KEY)
        destination=self.path.with_name("restored.db")
        with sqlite3.connect(self.path) as db:
            db.execute("DROP TRIGGER journal_budgets_UPDATE")
            db.execute("UPDATE budgets SET remaining=999 WHERE tenant='alpha'")
        with self.assertRaises(IntegrityError):
            self.k.verify(self.admin)
        result=rebuild(self.path,destination,self.admin,checkpoint=checkpoint,key=KEY)
        self.assertEqual(result["disposition"],"quarantine_only")
        self.assertTrue(result["requires_external_effect_reconciliation"])
        restored=Kernel(destination,clock=self.k.clock)
        self.assertEqual(restored.verify(self.admin),result["head"])
        self.assertEqual(restored.operations(self.admin)["budget_remaining"],2)
        self.assertEqual(Outbox(restored,self.sink).status(self.admin,"e")["state"],"confirmed")
        with self.assertRaises(Conflict):
            rebuild(self.path,destination,self.admin,checkpoint=checkpoint,key=KEY)
        with self.assertRaises(IntegrityError):
            self.k.verify(self.admin)

    def test_restore_rejects_stale_checkpoint_and_wrong_key(self):
        old=self.k.checkpoint(self.admin,KEY)
        self.enqueue()
        destination=self.path.with_name("restored.db")
        for key in (KEY,b"x"*32):
            with self.assertRaises(IntegrityError):
                rebuild(self.path,destination,self.admin,checkpoint=old,key=key)
            self.assertFalse(destination.exists())

def challenges():
    result=[]
    for index,family in enumerate(("budget","deadline","dependency","shock","capacity","failure")):
        s=scenario()
        s["jobs"][0]["value"]+=index+1
        if family=="deadline":
            s["jobs"][1]["deadline"]=3
        elif family=="dependency":
            s["jobs"].append(dict(s["jobs"][1],id="c",depends=["b"],value=4))
        elif family=="shock":
            s["shock_ppm"]=500000
            s["shock_multiplier"]=2
        elif family=="failure":
            s["jobs"][0]["success_ppm"]=0
        result.append({"id":f"case-{index}","family":family,"scenario":s})
    return result

class Suite(unittest.TestCase):
    def setUp(self):
        # Reuse fixture helpers without inheriting and rerunning its test methods.
        self.fixture=test_phase6.PhaseSix()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.f=self.fixture
        self.q=Qualification(self.f.k)
        self.f.experiment()
        self.curator=Principal("alpha","curator","reviewer")
        self.evaluator=Principal("alpha","evaluator","reviewer")

    def register(self,cases=None):
        return self.q.register(self.curator,"suite","exp",challenges() if cases is None else cases,trials=32)

    def test_suite_precommit_release_binding(self):
        x=self.register()
        with self.assertRaises(Denied):
            self.q.evaluate(self.curator,"suite",spec_hash=x["digest"],seed=31,reason="self")
        y=self.q.evaluate(self.evaluator,"suite",spec_hash=x["digest"],seed=31,reason="independent")
        self.assertEqual(y["state"],"qualified")
        self.assertEqual(y["report"]["case_count"],6)
        self.assertGreaterEqual(y["report"]["wins"],4)
        with self.assertRaises(Conflict):
            self.q.evaluate(self.evaluator,"suite",spec_hash=x["digest"],seed=32,reason="resample")
        self.f.baseline()
        result=self.f.rsi.start(self.f.admin,"rollout","exp","analyze",qualification_id="suite")
        self.assertEqual(result["state"],"canary")
        with self.f.k.transaction(write=False) as db:
            row=db.execute("SELECT spec FROM rsi_rollouts").fetchone()
            self.assertEqual(json.loads(row["spec"])["qualification"]["report_digest"],y["report_digest"])
        self.f.k.verify(self.f.admin)

    def test_suite_rejects_cosmetic_duplicate_and_missing_family(self):
        cases=challenges()
        cases[0]["scenario"]=scenario()
        for j in cases[0]["scenario"]["jobs"]:
            j["id"]="renamed-"+j["id"]
        with self.assertRaises(Invalid):
            self.register(cases)
        with self.assertRaises(Invalid):
            self.register(challenges()[:-1])

    def test_adversarial_case_blocks_even_large_wins(self):
        cases=challenges()
        s=cases[0]["scenario"]
        s["jobs"][0].update(value=10,units=2)
        s["jobs"][1].update(value=7,units=1)
        s["budget"]=2
        x=self.register(cases)
        y=self.q.evaluate(self.evaluator,"suite",spec_hash=x["digest"],seed=31,reason="adversarial")
        self.assertEqual(y["state"],"rejected")
        self.f.baseline()
        with self.assertRaises(Conflict):
            self.f.rsi.start(self.f.admin,"rollout","exp","analyze",qualification_id="suite")

    def test_strict_release_requires_suite_and_expiration(self):
        from file_system.manifest import Registry
        Registry(self.f.k).enforce(self.f.admin,reason="strict qualification")
        with self.f.k.transaction(write=False) as db:
            with self.assertRaises(Conflict):
                release_evidence(self.f.k,db,self.f.admin,"exp",None)
        x=self.register()
        self.q.evaluate(self.evaluator,"suite",spec_hash=x["digest"],seed=31,reason="review")
        self.f.now+=8*86400*10**9
        with self.f.k.transaction(write=False) as db:
            with self.assertRaises(Conflict):
                release_evidence(self.f.k,db,self.f.admin,"exp","suite")

class Model(unittest.TestCase):
    def test_exhaustive_small_model(self):
        r=verify_model()
        self.assertTrue(r["verified"],r)
        self.assertGreater(r["states"],20)
        self.assertEqual(r["terminals"],["confirmed","confirmed_stale","sealed"])
