"""Prospective reliability, incident graph, witness quorum and factual RSI diagnostics."""
import concurrent.futures
import copy
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from file_system import Kernel,Principal,Conflict,Denied,Invalid,IntegrityError
from file_system.forecast import Forecast,HORIZON
from file_system.immunity import assess
from file_system.healing import Healing
from file_system.vibe import Performance
from file_system.quorum import Roster,Witness,public_key,certificate,verify_certificate,compare_certificates
from file_system.restore import rebuild_quorum
from file_system.receipt_audit import inspect
from file_system.impact import analyze
import test_phase6
import test_phase7

class Fixture(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder=Path(folder.name)
        self.path=self.folder/"kernel.db"
        self.now=10**15
        self.k=Kernel(self.path,clock=lambda:self.now)
        self.admin=Principal("alpha","admin","admin")
        self.reviewer=Principal("alpha","reviewer","reviewer")
        self.manager=Principal("alpha","manager","orchestrator","coordinate")
        self.agent=Principal("alpha","worker","agent","analyze")
        self.other=Principal("beta","admin","admin")

    def submit(self,name,dependencies=(),lease=600):
        self.k.submit(self.manager,name,"analyze",{},dependencies)
        return self.k.claim(self.agent,lease_seconds=lease)

    def finish(self,task,failed=False):
        self.k.complete(self.agent,task["task_id"],task["fence"],{},failed=failed)

class ForecastTests(Fixture):
    def setUp(self):
        super().setUp()
        self.forecast=Forecast(self.k)

    def test_no_future_leakage_and_independent_settlement(self):
        a=self.submit("a")
        b=self.submit("b")
        x=self.forecast.capture(self.manager,"batch","analyze")
        self.assertEqual(x["spec"]["training_samples"],0)
        self.assertTrue(all(m["risk_ppm"]==500000 and not m["supported"] for m in x["spec"]["members"]))
        self.finish(a)
        self.finish(b,failed=True)
        with self.assertRaises(Conflict):
            self.forecast.settle(self.reviewer,"batch",spec_hash=x["digest"])
        with self.assertRaises(Denied):
            self.forecast.status(self.other,"batch")
        self.now+=HORIZON
        with self.assertRaises(Denied):
            self.forecast.settle(Principal("alpha","manager","admin"),"batch",spec_hash=x["digest"])
        result=self.forecast.settle(self.reviewer,"batch",spec_hash=x["digest"])["report"]
        self.assertEqual(result["score"]["misses"],1)
        self.assertEqual(result["score"]["brier"],.25)
        self.assertEqual(result["supported_score"]["samples"],0)
        with self.assertRaises(Conflict):
            self.forecast.settle(self.reviewer,"batch",spec_hash=x["digest"])
        self.k.verify(self.admin)

    def test_history_used_only_after_settlement_and_no_double_count(self):
        tasks=[self.submit(f"task-{i:02}") for i in range(20)]
        x=self.forecast.capture(self.manager,"training","analyze")
        with self.assertRaises(Conflict):
            self.forecast.capture(self.manager,"duplicate","analyze")
        for task in tasks[:18]:
            self.finish(task)
        self.now+=HORIZON
        self.forecast.settle(self.reviewer,"training",spec_hash=x["digest"])
        self.submit("fresh")
        future=self.forecast.capture(self.manager,"future","analyze")
        self.assertEqual(future["spec"]["training_samples"],20)
        self.assertEqual(len(future["spec"]["members"]),1)
        member=future["spec"]["members"][0]
        self.assertTrue(member["supported"])
        self.assertLess(member["risk_ppm"],200000)
        self.assertEqual(future["spec"]["training_pins"][0]["batch"],"training")
        self.now+=HORIZON
        self.forecast.settle(self.reviewer,"future",spec_hash=future["digest"])
        self.assertEqual(self.forecast.calibration(self.admin,"analyze")["supported"]["samples"],1)
        self.k.verify(self.admin)

    def test_old_fence_and_late_completion_are_misses(self):
        task=self.submit("retry",lease=10)
        x=self.forecast.capture(self.manager,"batch","analyze")
        self.now+=11*10**9
        Healing(self.k).sweep(self.admin)
        replacement=self.k.claim(self.agent,lease_seconds=600)
        self.assertNotEqual(task["fence"],replacement["fence"])
        self.finish(replacement)
        late=self.submit("late")
        self.now+=HORIZON
        self.forecast.settle(self.reviewer,"batch",spec_hash=x["digest"])
        result=self.forecast.status(self.admin,"batch")["report"]
        self.assertEqual(result["outcomes"][0]["miss"],1)
        self.finish(late)
        self.k.verify(self.admin)

    def test_clock_rollback_refuses_attribution(self):
        t=self.submit("a")
        x=self.forecast.capture(self.manager,"batch","analyze")
        self.now-=1
        self.finish(t)
        self.now+=HORIZON+1
        with self.assertRaises(IntegrityError):
            self.forecast.settle(self.reviewer,"batch",spec_hash=x["digest"])
        report=self.forecast.invalidate(self.reviewer,"batch",spec_hash=x["digest"])
        self.assertEqual(report["state"],"invalidated")
        self.submit("b")
        future=self.forecast.capture(self.manager,"new","analyze")
        self.assertEqual(future["spec"]["training_samples"],0)
        self.assertEqual([m["task_id"] for m in future["spec"]["members"]],["b"])

    def test_cannot_invalidate_without_ledger_proof(self):
        self.submit("a")
        x=self.forecast.capture(self.manager,"batch","analyze")
        with self.assertRaises(Conflict):
            self.forecast.invalidate(self.reviewer,"batch",spec_hash=x["digest"])

class ImmunityTests(Fixture):
    def test_diamond_blast_radius_deduplicates_descendants(self):
        task=self.submit("root",lease=10)
        for name,deps in [("left",["root"]),("right",["root"]),("join",["left","right"])]:
            self.k.submit(self.manager,name,"analyze",{},deps)
        report=assess(self.k,self.admin)
        item=report["findings"][0]
        self.assertEqual(item["task_id"],"root")
        self.assertEqual(item["blast_radius"]["descendants"],3)
        self.assertEqual(item["blast_radius"]["max_shortest_path"],2)
        self.assertEqual(item["signature"]["reason"],"lease_near_expiry")
        self.assertEqual(assess(self.k,self.other)["task_count"],0)

    def test_history_distinguishes_verified_recovery_from_containment(self):
        self.submit("a",lease=1)
        self.now+=2*10**9
        result=Healing(self.k).sweep(self.admin)
        incident=result["actions"][0]["incident_id"]
        task=self.k.claim(self.agent)
        self.finish(task)
        Performance(self.k).review(self.reviewer,"a",quality=99,governance=99,collaboration=99,
                                   target_seconds=5,evidence="verified")
        item=Healing(self.k).list(self.admin)["items"][0]
        Healing(self.k).verify_recovery(self.reviewer,incident,evidence_hash=item["digest"])
        Healing(self.k).close(self.reviewer,incident,evidence_hash=item["digest"],reason="verified")
        self.submit("b",lease=1)
        self.now+=2*10**9
        report=assess(self.k,self.admin)
        match=next(x for x in report["findings"] if x["task_id"]=="b")
        self.assertEqual(match["historical_matches"],1)
        self.assertEqual(match["verified_recoveries"],1)
        self.assertEqual(match["historical_evidence"][0]["state"],"closed")
        self.k.verify(self.admin)

    def test_reports_never_mutate_state(self):
        self.submit("a",lease=1)
        before=self.k.verify(self.admin)
        assess(self.k,self.reviewer)
        self.assertEqual(self.k.verify(self.admin),before)

class QuorumTests(Fixture):
    def setUp(self):
        super().setUp()
        self.seeds={f"w{i}":bytes([i+1])*32 for i in range(4)}
        self.roster=Roster({name:public_key(seed) for name,seed in self.seeds.items()},3,1)
        self.witnesses=[Witness(self.folder/(name+".db"),self.roster,name,seed) for name,seed in self.seeds.items()]

    def votes(self,k=None):
        return [w.vote(k or self.k,self.admin) for w in self.witnesses[:3]]

    def test_honest_intersection_and_duplicate_keys(self):
        with self.assertRaises(Invalid):
            Roster(self.roster.keys,2,1)
        duplicate=dict(self.roster.keys)
        duplicate["w3"]=duplicate["w0"]
        with self.assertRaises(Invalid):
            Roster(duplicate,3,1)

    def test_replay_consistent_and_same_height_fork_refused(self):
        self.k.set_budget(self.admin,"worker",4)
        initial=self.votes()
        self.assertEqual(initial,self.votes())
        fork=Kernel(self.folder/"fork.db",clock=self.k.clock)
        fork.set_budget(self.admin,"worker",7)
        with self.assertRaises(Conflict):
            self.witnesses[0].vote(fork,self.admin)
        self.k.set_budget(self.admin,"worker",5)
        newer=self.votes()
        old=certificate(self.roster,initial)
        new=certificate(self.roster,newer)
        self.assertEqual(compare_certificates(self.roster,old,new)["relation"],"different_height_requires_prefix_proof")
        self.assertEqual(compare_certificates(self.roster,new,new)["relation"],"identical")
        self.assertEqual(verify_certificate(self.roster,new),self.k.verify(self.admin))
        self.assertEqual(newer[0]["body"]["previous"],old["head"])

    def test_duplicate_and_tampered_vote_rejected(self):
        self.k.set_budget(self.admin,"worker",4)
        votes=self.votes()
        with self.assertRaises(Conflict):
            certificate(self.roster,[votes[0],votes[0],votes[1]])
        changed=copy.deepcopy(votes)
        changed[0]["body"]["head"]["digest"]="f"*64
        with self.assertRaises(IntegrityError):
            certificate(self.roster,changed)
        with self.assertRaises(Invalid):
            certificate(self.roster,votes[:2])

    def test_two_conflicting_certificates_expose_double_signers(self):
        self.k.set_budget(self.admin,"worker",4)
        first=certificate(self.roster,self.votes())
        fork=Kernel(self.folder/"fork.db",clock=self.k.clock)
        fork.set_budget(self.admin,"worker",9)
        # Simulate a breach of the witness-storage assumption, not a permitted
        # production operation: independent empty stores with the same keys.
        second=certificate(self.roster,[Witness(self.folder/(name+"-clone.db"),self.roster,name,seed).vote(fork,self.admin)
            for name,seed in list(self.seeds.items())[:3]])
        result=compare_certificates(self.roster,first,second)
        self.assertEqual(result["relation"],"conflicting_same_height")
        self.assertEqual(result["equivocators"],["w0","w1","w2"])

    def test_quorum_reconstruction_from_damaged_projection(self):
        self.k.set_budget(self.admin,"worker",4)
        cert=certificate(self.roster,self.votes())
        with sqlite3.connect(self.path) as db:
            db.execute("DROP TRIGGER journal_budgets_UPDATE")
            db.execute("UPDATE budgets SET remaining=999")
        dest=self.folder/"restore.db"
        report=rebuild_quorum(self.path,dest,self.admin,certificate=cert,roster=self.roster)
        self.assertEqual(report["head"],cert["head"])
        self.assertEqual(Kernel(dest).operations(self.admin)["budget_remaining"],4)
        self.assertEqual(report["disposition"],"quarantine_only")
        with self.assertRaises(IntegrityError):
            self.k.verify(self.admin)

    def test_witness_concurrent_idempotence_and_persistence(self):
        self.k.set_budget(self.admin,"worker",5)
        w=self.witnesses[0]
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            votes=list(pool.map(lambda _:w.vote(self.k,self.admin),range(4)))
        self.assertTrue(all(x==votes[0] for x in votes))
        reopened=Witness(w.path,self.roster,"w0",self.seeds["w0"])
        self.assertEqual(reopened.vote(self.k,self.admin),votes[0])

class ReceiptAuditTests(unittest.TestCase):
    def setUp(self):
        self.f=test_phase7.Effects()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def test_missing_terminal_receipt_detected_without_retry(self):
        self.f.enqueue()
        self.f.box.dispatch(self.f.manager,"e")
        self.assertEqual(inspect(self.f.k,self.f.admin,self.f.sink)["disposition"],"consistent_snapshot")
        with sqlite3.connect(self.f.target) as db:
            db.execute("DELETE FROM receipts")
        report=inspect(self.f.k,self.f.admin,self.f.sink)
        self.assertEqual(report["findings"],[{"effect_id":"e","finding":"terminal_receipt_missing"}])
        self.assertEqual(self.f.status()["state"],"confirmed")

    def test_ambiguous_receipt_and_orphan_detected(self):
        self.f.enqueue()
        row=self.f.box._claim(self.f.manager,"e",1)
        self.f.sink.apply("alpha","e",row["request_hash"],deadline=row["dispatch_until_ns"])
        self.f.sink.seal("alpha","orphan","1"*64)
        findings=inspect(self.f.k,self.f.admin,self.f.sink)["findings"]
        self.assertEqual([x["finding"] for x in findings],["receipt_requires_reconciliation","orphan_target_receipt"])

class ImpactTests(unittest.TestCase):
    def setUp(self):
        self.f=test_phase6.PhaseSix()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def test_factual_matching_and_outcome_sensitivity(self):
        self.f.start()
        self.f.plan("candidate",[test_phase6.spec("a",1),test_phase6.spec("b",20),test_phase6.spec("c",10)])
        for _ in range(3):
            self.f.finish(self.f.k.claim(self.f.agent))
        result=analyze(self.f.k,self.f.admin,"rollout")
        self.assertFalse(result["causal_identification"])
        self.assertEqual(result["exposure_count"],3)
        self.assertEqual(result["matched"],3)
        self.assertEqual(result["metrics"]["quality"]["observed_mean_delta"],0)
        self.assertEqual(len({x["control"] for x in result["pairs"]}),3)
        self.f.k.verify(self.f.admin)

    def test_missing_review_cannot_be_dropped_from_bounds(self):
        self.f.start()
        self.f.plan("candidate",[test_phase6.spec("a",1),test_phase6.spec("b",20)])
        self.f.finish(self.f.k.claim(self.f.agent),review=False)
        result=analyze(self.f.k,self.f.admin,"rollout")
        self.assertEqual(result["metrics"]["quality"]["all_exposure_lower_bound"],-100)
        self.assertEqual(result["metrics"]["quality"]["all_exposure_upper_bound"],100)
