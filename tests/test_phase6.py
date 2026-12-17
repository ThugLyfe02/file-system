"""RSI deployment boundary, real crash recovery and advanced evidence tools."""
import concurrent.futures
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from file_system import Kernel,Principal,Denied,Conflict,Invalid,IntegrityError
from file_system.planner import Planner
from file_system.vibe import Performance,DAY
from file_system.improvement import ImprovementLab
from file_system.rsi import RSI
from file_system.healing import Healing
from file_system.gateway import Gateway,local_services,Service
from file_system.digital_twin import profile,intervene
from file_system.mutation_lab import mutation_test
from file_system.knowledge_health import inspect
from file_system.knowledge import fact_record
from file_system.decision_attestation import sign,verify

def spec(sid,value=10,units=1,evidence=None):
    return {"id":sid,"crew":"analyze","objective":"study "+sid,"units":units,"value":value,
            "risk":"read","depends":[],"evidence":evidence or []}

def scenario():
    def job(id,value):
        return {"id":id,"crew":"analyze","duration":1,"jitter":0,"units":1,"value":value,
                "success_ppm":1000000,"deadline":None,"depends":[]}
    return {"jobs":[job("a",1),job("b",20)],"capacity":{"analyze":1},"budget":1,"shock_ppm":0,"shock_multiplier":1}

class PhaseSix(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"state.db"
        self.now=100*DAY
        self.k=Kernel(self.path,clock=lambda:self.now)
        self.admin=Principal("alpha","admin","admin")
        self.reviewer=Principal("alpha","reviewer","reviewer","oversight")
        self.release=Principal("alpha","release","admin")
        self.promoter=Principal("alpha","promoter","reviewer","oversight")
        self.agent=Principal("alpha","worker","agent","analyze")
        self.manager=Principal("alpha","manager","orchestrator","coordinate")
        self.other=Principal("beta","admin","admin")
        self.planner=Planner(self.k)
        self.performance=Performance(self.k)
        self.lab=ImprovementLab(self.k)
        self.rsi=RSI(self.k)
        self.heal=Healing(self.k)

    def plan(self,id,steps):
        x=self.planner.propose(self.manager,id,steps,budget=sum(s["units"] for s in steps))
        self.planner.approve(self.reviewer,id,spec_hash=x["spec_hash"])
        self.planner.commit(self.manager,id,spec_hash=x["spec_hash"])

    def finish(self,task,*,failed=False,quality=95,governance=95,review=True):
        self.now+=1_000_000_000
        self.k.complete(self.agent,task["task_id"],task["fence"],{"done":True},failed=failed)
        if review:
            self.performance.review(self.reviewer,task["task_id"],quality=quality,governance=governance,
                                    collaboration=95,target_seconds=3,evidence="verified")

    def baseline(self,plan_id="baseline"):
        self.plan(plan_id,[spec("a"),spec("b"),spec("c")])
        for i in range(3):
            self.finish(self.k.claim(self.agent))

    def experiment(self,id="exp"):
        x=self.lab.propose(self.manager,id,scenario(),"fifo","density",seed=10,trials=32)
        y=self.lab.qualify(self.reviewer,id,spec_hash=x["digest"],holdout_seed=20,reason="independent")
        self.lab.close(self.release,id,report_hash=y["report_digest"],reason="endorsed")

    def start(self,**kwargs):
        self.baseline()
        self.experiment()
        return self.rsi.start(self.admin,"rollout","exp","analyze",canary_claims=3,promoted_claims=3,**kwargs)

    def promote(self,x):
        status=self.rsi.status(self.admin,"rollout")
        return self.rsi.promote(self.promoter,"rollout",spec_hash=x["digest"],observation_hash=status["observation_digest"])

    def memory(self,path,body,version=0):
        self.k.put(self.agent,path,body,source="fixture",expected_version=version)
        self.k.promote(self.reviewer,path,expected_version=version+1,reason="verified")
        return self.k.read(self.agent,path)

    def test_rsi_real_scheduler_promotes_and_finishes_bounded_epoch(self):
        x=self.start()
        self.plan("canary",[spec("a",1),spec("b",2),spec("c",30)])
        claimed=[]
        for _ in range(3):
            t=self.k.claim(self.agent)
            claimed.append(t["task_id"])
            self.finish(t)
        self.assertEqual(claimed,["canary-c","canary-b","canary-a"])
        self.assertEqual(self.promote(x)["state"],"promoted")
        self.plan("promoted",[spec("a",1),spec("b",2),spec("c",30)])
        for _ in range(3):
            self.finish(self.k.claim(self.agent))
        self.assertEqual(self.rsi.status(self.admin,"rollout")["state"],"completed")
        self.plan("default",[spec("a",1),spec("b",30)])
        self.assertEqual(self.k.claim(self.agent)["task_id"],"default-a")
        self.k.verify(self.admin)

    def test_rsi_independent_review_and_exact_observation(self):
        x=self.start()
        self.plan("canary",[spec("a"),spec("b"),spec("c")])
        for _ in range(3):
            self.finish(self.k.claim(self.agent))
        status=self.rsi.status(self.admin,"rollout")
        with self.assertRaises(Denied):
            self.rsi.promote(self.admin,"rollout",spec_hash=x["digest"],observation_hash=status["observation_digest"])
        with self.assertRaises(Conflict):
            self.rsi.promote(self.promoter,"rollout",spec_hash=x["digest"],observation_hash="0"*64)
        self.assertEqual(self.promote(x)["state"],"promoted")

    def test_rsi_automatic_rollback_on_actual_task_failure(self):
        self.start()
        self.plan("candidate",[spec("a",1),spec("b",20),spec("c",10)])
        t=self.k.claim(self.agent)
        self.assertEqual(t["task_id"],"candidate-b")
        self.finish(t,failed=True,review=False)
        self.assertEqual(self.rsi.status(self.admin,"rollout")["state"],"rolled_back")
        self.assertEqual(self.k.claim(self.agent)["task_id"],"candidate-a")
        self.k.verify(self.admin)

    def test_rsi_immediate_governance_review_rollback(self):
        self.start()
        self.plan("candidate",[spec("a",1),spec("b",20)])
        self.finish(self.k.claim(self.agent),governance=75)
        self.assertEqual(self.rsi.status(self.admin,"rollout")["state"],"rolled_back")

    def test_rsi_rollback_on_expired_lease_after_restart(self):
        self.start()
        self.plan("candidate",[spec("a",1),spec("b",20)])
        t=self.k.claim(self.agent,lease_seconds=1)
        self.now+=2_000_000_000
        restarted=Kernel(self.path,clock=lambda:self.now)
        Healing(restarted).sweep(self.admin)
        self.assertEqual(RSI(restarted).status(self.admin,"rollout")["state"],"rolled_back")
        self.assertEqual(restarted.claim(self.agent)["task_id"],"candidate-a")
        with self.assertRaises(Conflict):
            restarted.complete(self.agent,t["task_id"],t["fence"],{})
        restarted.verify(self.admin)

    def test_rsi_ttl_falls_back_without_candidate_exposure(self):
        self.start(ttl_seconds=60)
        self.now+=61_000_000_000
        self.plan("candidate",[spec("a",1),spec("b",20)])
        self.assertEqual(self.k.claim(self.agent)["task_id"],"candidate-a")
        self.assertEqual(self.rsi.status(self.admin,"rollout")["reason"],"epoch_expired")

    def test_rsi_cannot_skip_reviews_and_pending_cap(self):
        x=self.start(max_pending=1)
        self.plan("candidate",[spec("a",1),spec("b",20),spec("c",10)])
        first=self.k.claim(self.agent)
        second=self.k.claim(self.agent)
        self.assertEqual(first["task_id"],"candidate-b")
        self.assertEqual(second["task_id"],"candidate-a")
        self.assertEqual(self.rsi.status(self.admin,"rollout")["observations"]["canary_claims"],1)
        with self.assertRaises(Conflict):
            self.promote(x)

    def test_unreviewed_task_payload_cannot_game_scheduler(self):
        self.start()
        self.k.submit(self.manager,"aaa","analyze",{"planned_units":1,"value":99999})
        self.plan("candidate",[spec("a",1),spec("b",20)])
        self.assertEqual(self.k.claim(self.agent)["task_id"],"aaa")
        self.assertEqual(self.rsi.status(self.admin,"rollout")["observations"]["canary_claims"],0)

    def test_rsi_rejects_sparse_baseline_and_cross_tenant(self):
        self.experiment()
        with self.assertRaises(Conflict):
            self.rsi.start(self.admin,"rollout","exp","analyze")
        with self.assertRaises(Conflict):
            self.rsi.start(self.other,"rollout","exp","analyze")
        self.baseline()
        self.rsi.start(self.admin,"rollout","exp","analyze")
        with self.assertRaises(Denied):
            self.rsi.status(self.other,"rollout")

    def test_rsi_generation_requires_new_evidence_and_predecessor(self):
        self.start()
        self.rsi.stop(self.promoter,"rollout",reason="controlled stop")
        self.experiment("exp2")
        with self.assertRaises(Conflict):
            self.rsi.start(self.admin,"generation2","exp2","analyze")
        with self.assertRaises(Conflict):
            self.rsi.start(self.admin,"generation2","exp2","analyze",predecessor="rollout")
        self.baseline("newbase")
        x=self.rsi.start(self.admin,"generation2","exp2","analyze",predecessor="rollout")
        self.assertEqual(x["generation"],2)
        self.assertIsNotNone(self.rsi.status(self.admin,"generation2")["spec"]["predecessor_evidence"])

    def test_lease_recovery_verification_requires_actual_review(self):
        self.k.submit(self.manager,"job","analyze",{})
        task=self.k.claim(self.agent,lease_seconds=1)
        self.now+=2_000_000_000
        result=self.heal.sweep(self.admin)
        incident=result["actions"][0]["incident_id"]
        self.assertEqual(result["actions"][0]["state"],"queued")
        self.assertEqual(self.heal.sweep(self.admin)["actions"],[])
        item=self.heal.list(self.reviewer)["items"][0]
        with self.assertRaises(Conflict):
            self.heal.verify_recovery(self.reviewer,incident,evidence_hash=item["digest"])
        retry=self.k.claim(self.agent)
        self.assertGreater(retry["fence"],task["fence"])
        self.finish(retry)
        proof=self.heal.verify_recovery(self.reviewer,incident,evidence_hash=item["digest"])
        self.assertEqual(proof["state"],"recovered")
        self.heal.close(self.reviewer,incident,evidence_hash=item["digest"],reason="recovered")
        self.assertEqual(self.heal.list(self.admin)["items"][0]["state"],"closed")
        self.k.verify(self.admin)

    def test_concurrent_watchdogs_only_recover_once(self):
        self.k.submit(self.manager,"job","analyze",{})
        self.k.claim(self.agent,lease_seconds=1)
        self.now+=2_000_000_000
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            out=list(pool.map(lambda _:self.heal.sweep(self.admin),range(2)))
        self.assertEqual(sum(len(x["actions"]) for x in out),1)
        self.assertEqual(len(self.heal.list(self.admin)["items"]),1)
        self.k.verify(self.admin)

    def test_real_process_death_after_dispatch_reservation(self):
        self.k.submit(self.manager,"job","analyze",{})
        task=self.k.claim(self.agent,lease_seconds=1)
        self.k.assess(self.reviewer,"worker",dict.fromkeys(("quality","reliability","efficiency","governance","collaboration"),95))
        self.k.set_budget(self.admin,"worker",10)
        code="""import os,sys
from file_system import Kernel,Principal
from file_system.gateway import Gateway,Service
k=Kernel(sys.argv[1],clock=lambda:int(sys.argv[2]))
p=Principal("alpha","worker","agent","analyze")
g=Gateway(k,[Service("crash",frozenset({"analyze"}),1,2,lambda payload:os._exit(42),task_required=True)])
g.invoke(p,"call","crash",{},task_id="job",fence=int(sys.argv[3]))
"""
        child=subprocess.run([sys.executable,"-c",code,str(self.path),str(self.now),str(task["fence"])],check=False)
        self.assertEqual(child.returncode,42)
        self.now+=301_000_000_000
        restarted=Kernel(self.path,clock=lambda:self.now)
        desk=Healing(restarted)
        desk.sweep(self.admin)
        self.assertEqual(restarted.task_status(self.admin,"job")["state"],"blocked")
        self.assertIsNone(restarted.claim(self.agent))
        items=desk.list(self.admin)["items"]
        call=next(x for x in items if x["kind"]=="calls")
        with self.assertRaises(Conflict):
            desk.close(self.reviewer,call["incident_id"],evidence_hash=call["digest"],reason="premature")
        desk.attest_worker_stopped(self.reviewer,"calls","call",reason="subprocess exit status verified")
        Gateway(restarted,[]).reconcile(self.reviewer,"call",evidence="local worker stopped; conservative disposition",outcome="abandoned")
        desk.close(self.reviewer,call["incident_id"],evidence_hash=call["digest"],reason="resolved")
        self.assertEqual(restarted.operations(self.admin)["budget_remaining"],9)
        restarted.verify(self.admin)

    def test_healer_fences_stale_active_plan_and_blocks_dependents(self):
        ref=self.memory("/company/analyze/fact","old")
        self.plan("plan",[spec("a",evidence=["/company/analyze/fact"])])
        t=self.k.claim(self.agent)
        self.k.submit(self.manager,"dependent","analyze",{},dependencies=[t["task_id"]])
        self.memory("/company/analyze/fact","new",ref["version"])
        self.heal.sweep(self.admin)
        self.heal.sweep(self.admin)
        self.assertEqual(self.k.task_status(self.admin,t["task_id"])["state"],"blocked")
        self.assertEqual(self.k.task_status(self.admin,"dependent")["state"],"blocked")
        with self.assertRaises(Conflict):
            self.k.complete(self.agent,t["task_id"],t["fence"],{})

    def test_healer_never_crosses_tenant(self):
        self.k.submit(self.manager,"job","analyze",{})
        self.k.claim(self.agent,lease_seconds=1)
        self.now+=2_000_000_000
        self.assertEqual(self.heal.sweep(self.other)["actions"],[])
        self.assertEqual(self.k.task_status(self.admin,"job")["state"],"running")

    def test_twin_uses_sealed_historical_observations_and_intervention(self):
        self.baseline()
        cursor=self.k.snapshot(self.admin)["through"]
        self.baseline("new")
        actual=profile(self.k,self.admin)
        before=profile(self.k,self.admin,through=cursor)
        self.assertEqual(actual["calibration_count"]+actual["holdout_count"],6)
        self.assertEqual(before["calibration_count"]+before["holdout_count"],3)
        result=intervene(scenario(),{"kind":"budget","units":2},seed=42,trials=32)
        self.assertEqual(result["delta_mean"],20)
        self.assertEqual(result["wins"],32)

    def test_mutation_lab_reports_surviving_probes(self):
        manifest={"apiVersion":"filesys/v1","kind":"Agent","subject":"worker","crew":"analyze",
                  "spec":{"read_prefixes":["/company/analyze/private"],"write_prefixes":["/company/analyze/private"],
                          "services":["checksum"],"providers":["local-extractive"],"claim_tasks":True}}
        result=mutation_test(self.k,self.admin,manifest,probes=[])
        self.assertGreater(result["killed"],0)
        self.assertGreater(result["survived"],0)
        stronger=mutation_test(self.k,self.admin,manifest,probes=[{"operation":"task","resource":None,"expect":True}])
        self.assertGreater(stronger["killed"],result["killed"])

    def test_knowledge_health_contradiction_gap_and_revision_cadence(self):
        a="/company/analyze/a"
        b="/company/analyze/b"
        self.memory(a,fact_record("service","status","up"))
        self.memory(b,fact_record("service","status","down"))
        result=inspect(self.k,self.admin,paths=[a,b],expected_facts=[{"subject":"other","predicate":"status"}])
        self.assertEqual({x["status"] for x in result["findings"]},{"contradiction","coverage_gap"})
        r=self.memory("/company/analyze/c","v0")
        for i in range(3):
            self.now+=DAY
            r=self.memory("/company/analyze/c",f"v{i+1}",r["version"])
        self.now+=DAY
        result=inspect(self.k,self.admin,paths=["/company/analyze/c"])
        self.assertEqual(result["findings"][0]["status"],"review_due")

    def test_adapter_circuit_open_single_probe_and_recovery(self):
        from file_system.circuit import status
        import threading
        self.k.assess(self.reviewer,"worker",dict.fromkeys(("quality","reliability","efficiency","governance","collaboration"),95))
        self.k.set_budget(self.admin,"worker",10)
        def failing(payload):
            raise RuntimeError("adapter unavailable")
        fail_gateway=Gateway(self.k,[Service("unstable",frozenset({"analyze"}),1,2,failing)])
        for call in ("first","second"):
            with self.assertRaises(Conflict):
                fail_gateway.invoke(self.agent,call,"unstable",{})
        self.assertEqual(status(self.k,self.admin)["circuits"][0]["state"],"open")
        with self.assertRaises(Denied):
            fail_gateway.invoke(self.agent,"third","unstable",{})
        self.assertEqual(self.k.operations(self.admin)["budget_remaining"],8)
        self.now+=31_000_000_000
        started=threading.Event()
        resume=threading.Event()
        def recover(payload):
            started.set()
            if not resume.wait(5):
                raise RuntimeError("test timeout")
            return {"ok":True}
        gateway=Gateway(self.k,[Service("unstable",frozenset({"analyze"}),1,2,recover)])
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(gateway.invoke,self.agent,"probe","unstable",{})
            try:
                self.assertTrue(started.wait(5))
                self.assertEqual(status(self.k,self.admin)["circuits"][0]["state"],"half_open")
                with self.assertRaises(Denied):
                    gateway.invoke(self.agent,"duplicate-probe","unstable",{})
            finally:
                resume.set()
            self.assertEqual(future.result()["state"],"complete")
        self.assertEqual(status(self.k,self.admin)["circuits"][0]["state"],"closed")
        self.assertEqual(self.k.operations(self.admin)["budget_remaining"],7)
        self.k.verify(self.admin)

    def test_unbound_dispatch_prevents_expired_task_replay(self):
        self.k.submit(self.manager,"job","analyze",{})
        t=self.k.claim(self.agent,lease_seconds=1)
        self.k.assess(self.reviewer,"worker",dict.fromkeys(("quality","reliability","efficiency","governance","collaboration"),95))
        self.k.set_budget(self.admin,"worker",10)
        Gateway(self.k,local_services()).invoke(self.agent,"unbound","checksum",{})
        self.now+=2_000_000_000
        self.heal.sweep(self.admin)
        self.assertIsNone(self.k.claim(self.agent))
        self.assertEqual(self.k.task_status(self.admin,"job")["state"],"blocked")

    def test_federated_learning_quarantine_and_peer_binding(self):
        from file_system.federated_learning import LearningExchange
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives import serialization
        x=self.start()
        self.plan("canary",[spec("a"),spec("b"),spec("c")])
        for _ in range(3):
            self.finish(self.k.claim(self.agent))
        self.rsi.stop(self.promoter,"rollout",reason="bounded evaluation ended")
        key=Ed25519PrivateKey.generate()
        raw=key.private_bytes(serialization.Encoding.Raw,serialization.PrivateFormat.Raw,serialization.NoEncryption())
        pub=key.public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)
        exchange=LearningExchange(self.k)
        bundle=exchange.export(self.admin,"rollout","bundle","beta",private_key=raw)
        summary=bundle["payload"]["summary"]
        self.assertNotIn("task_id",json.dumps(summary))
        self.assertNotIn("worker",json.dumps(summary))
        imported=exchange.import_bundle(self.other,bundle,pinned_peers={"alpha":pub})
        self.assertEqual(imported["state"],"quarantined")
        with self.assertRaises(Conflict):
            exchange.import_bundle(self.other,bundle,pinned_peers={"alpha":pub})
        with self.assertRaises(Denied):
            exchange.review(self.other,"bundle",bundle_hash=imported["digest"],approve=True,reason="self")
        reviewer=Principal("beta","reviewer","reviewer")
        report=exchange.review(reviewer,"bundle",bundle_hash=imported["digest"],approve=True,reason="independently reviewed")
        self.assertFalse(report["local_authority_changed"])
        self.k.verify(self.other)

    def test_decision_attestation_pinned_key_tamper(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives import serialization
        key=Ed25519PrivateKey.generate()
        raw=key.private_bytes(serialization.Encoding.Raw,serialization.PrivateFormat.Raw,serialization.NoEncryption())
        pub=key.public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)
        self.k.submit(self.manager,"job","analyze",{})
        t=self.k.claim(self.agent)
        self.finish(t)
        attestation=sign(self.k,self.admin,"job",private_key=raw)
        self.assertTrue(verify(self.k,self.reviewer,attestation,public_key=pub)["verified"])
        altered=copy.deepcopy(attestation)
        altered["payload"]["task_id"]="fake"
        with self.assertRaises(IntegrityError):
            verify(self.k,self.reviewer,altered,public_key=pub)
        with self.assertRaises(IntegrityError):
            verify(self.k,self.other,attestation,public_key=pub)

if __name__=="__main__":
    unittest.main()
