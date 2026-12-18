"""Reference-grade adversarial and end-to-end tests for Phase 5."""
import concurrent.futures
import copy
import json
from pathlib import Path
import tempfile
import unittest

from file_system import Kernel,Principal,Denied,Conflict,Invalid,IntegrityError
from file_system.counterfactual import compare,simulate,gate
from file_system.improvement import ImprovementLab
from file_system.repair import RepairDesk
from file_system.consolidation import Consolidation
from file_system.decision_trace import reconstruct,explain_task
from file_system.policy_lab import evaluate,effective
from file_system.manifest import Registry
from file_system.allocation import allocate
from file_system.governance_signal import signals
from file_system.vibe import Performance,DAY
from file_system.gateway import Gateway,local_services
from file_system.kernel import digest

def job(id,*,value=10,units=1,duration=2,jitter=0,success=1000000,deadline=None,depends=None,crew="analyze"):
    return {"id":id,"value":value,"units":units,"duration":duration,"jitter":jitter,"success_ppm":success,
            "deadline":deadline,"depends":depends or [],"crew":crew}

def scenario(jobs=None,*,budget=1,shock=0):
    return {"jobs":jobs or [job("cheap",value=1),job("valuable",value=20)],"capacity":{"analyze":1},
            "budget":budget,"shock_ppm":shock,"shock_multiplier":3}

def option(id,values,*,cost=1,depends=None,eligible=True,crew="analyze"):
    return {"id":id,"crew":crew,"cost":cost,"utility":dict(zip(("good","bad"),values)),
            "depends":depends or [],"eligible":eligible}

class SimulationTests(unittest.TestCase):
    def test_reproducible_paired_weather(self):
        s=scenario([job("one",duration=4,jitter=3,success=750000),job("two",value=20,duration=4,jitter=2)],shock=300000)
        a=compare(s,"fifo","density",seed=234,trials=64)
        self.assertEqual(a,compare(s,"fifo","density",seed=234,trials=64))
        self.assertNotEqual(a["result_digest"],compare(s,"fifo","density",seed=235,trials=64)["result_digest"])
        self.assertEqual(simulate(s,"fifo",seed=4)["world_digest"],simulate(s,"density",seed=4)["world_digest"])
        self.assertEqual(sum(a["paired"][k] for k in ("wins","losses","ties")),64)

    def test_qualification_positive_and_reverse(self):
        report=compare(scenario(),"fifo","density",seed=1,trials=32)
        self.assertTrue(gate(report)["qualified"])
        self.assertEqual(report["paired"]["mean_value_delta"],19)
        self.assertFalse(gate(compare(scenario(),"density","fifo",seed=1,trials=32))["qualified"])

    def test_dependencies_fail_closed(self):
        s=scenario([job("root",success=0),job("child",depends=["root"],value=100),job("unrelated")],budget=3)
        out=simulate(s,"risk-adjusted",seed=1)
        self.assertEqual(out["blocked"],1)
        self.assertEqual(out["failed"],1)
        self.assertEqual(out["spent"],2)
        self.assertNotIn("child",[e["id"] for e in out["trace"] if e["event"]=="start"])

    def test_deadline_and_hard_budget(self):
        s=scenario([job("long",duration=3,deadline=1),job("short",duration=1,deadline=1)],budget=1)
        self.assertEqual(simulate(s,"fifo",seed=23)["value"],0)
        self.assertEqual(simulate(s,"deadline",seed=23)["spent"],1)
        self.assertEqual(simulate(s,"fifo",seed=23)["late"],1)

    def test_risk_adjusted_uses_ex_ante_not_realized_draws(self):
        s=scenario([job("risky",value=100,success=0),job("sound",value=10)])
        self.assertEqual(simulate(s,"risk-adjusted",seed=3)["value"],10)
        self.assertEqual(simulate(s,"density",seed=3)["value"],0)

    def test_invalid_inputs(self):
        for invalid in [scenario([job("child",depends=["missing"])]),scenario([job("same"),job("same")]),
                        scenario([job("bad",jitter=2)]),scenario(budget=-1)]:
            with self.assertRaises(Invalid):
                simulate(invalid,"fifo",seed=1)
        with self.assertRaises(Invalid):
            compare(scenario(),"fifo","fifo",seed=1)

    def test_shared_shock_affects_all_jobs(self):
        s=scenario([job("first",duration=4),job("second",duration=4)],budget=2,shock=1000000)
        self.assertEqual(simulate(s,"fifo",seed=1)["elapsed"],24)

class AllocationTests(unittest.TestCase):
    def test_robust_option_over_high_expected_risk(self):
        result=allocate([option("volatile",(100,-10)),option("safe",(20,20))],budget=1,scenario_ids=["good","bad"])
        self.assertEqual(result["selected"],["safe"])
        self.assertEqual(result["worst_utility"],20)
        self.assertFalse(result["execution"])

    def test_dependency_closure_and_crew_limit(self):
        options=[option("base",(0,0)),option("dependent",(100,100),depends=["base"]),option("free",(4,4),crew="operate")]
        r=allocate(options,budget=2,scenario_ids=["good","bad"],crew_limits={"analyze":1})
        self.assertEqual(r["selected"],["free"])
        r=allocate(options,budget=2,scenario_ids=["good","bad"])
        self.assertEqual(r["selected"],["base","dependent"])

    def test_ineligible_prerequisite_and_abstention(self):
        options=[option("bad",(-1,-1),eligible=False),option("dependent",(100,100),depends=["bad"]),option("loss",(-1,-1))]
        result=allocate(options,budget=3,scenario_ids=["good","bad"])
        self.assertEqual(result["selected"],[])
        self.assertEqual(result["cost"],0)

    def test_exact_optimum_beats_greedy_density(self):
        options=[option("greedy",(9,9),cost=3),option("pair1",(5,5),cost=2),option("pair2",(5,5),cost=2)]
        result=allocate(options,budget=4,scenario_ids=["good","bad"])
        self.assertEqual(result["selected"],["pair1","pair2"])

    def test_invalid_dependency(self):
        with self.assertRaises(Invalid):
            allocate([option("x",(4,4),depends=["x"])],budget=2,scenario_ids=["good","bad"])

class PhaseFive(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.now=100*DAY
        self.path=Path(self.temp.name)/"kernel.db"
        self.kernel=Kernel(self.path,clock=lambda:self.now)
        self.admin=Principal("alpha","admin","admin")
        self.reviewer=Principal("alpha","review","reviewer","oversight")
        self.release=Principal("alpha","release","admin")
        self.manager=Principal("alpha","manager","orchestrator","coordinate")
        self.agent=Principal("alpha","worker","agent","analyze")
        self.other=Principal("beta","admin","admin")
        self.lab=ImprovementLab(self.kernel)
        self.desk=RepairDesk(self.kernel)
        self.reg=Registry(self.kernel)

    def memory(self,path,body,version=0,ttl=None):
        self.kernel.put(self.agent,path,body,source="fixture",expected_version=version,ttl_seconds=ttl)
        self.kernel.promote(self.reviewer,path,expected_version=version+1,reason="reviewed")
        r=self.kernel.read(self.agent,path)
        return {"path":path,"version":r["version"],"digest":r["digest"],"quote":body}

    def consolidated(self):
        ref=self.memory("/company/analyze/source","verified claim")
        path="/company/analyze/consolidated/summary"
        c=Consolidation(self.kernel)
        proposal=c.propose(self.agent,"p",path,expected_version=0,excerpts=[ref],title="Learning")
        c.review(self.reviewer,"p",spec_hash=proposal["digest"],approve=True,reason="approved")
        return ref,path

    def revise(self,ref,body="verified claim plus context"):
        return self.memory(ref["path"],body,version=ref["version"])

    def manifest(self,read=None,services=None):
        return {"apiVersion":"filesys/v1","kind":"Agent","subject":"worker","crew":"analyze",
                "spec":{"read_prefixes":read or ["/company/analyze/allowed"],"write_prefixes":["/company/analyze/allowed"],
                        "services":services if services is not None else ["checksum"],"providers":["local-extractive"],"claim_tasks":True}}

    def test_experiment_independent_lifecycle_and_replay(self):
        x=self.lab.propose(self.manager,"exp",scenario(),"fifo","density",seed=10,trials=32)
        with self.assertRaises(Conflict):
            self.lab.qualify(self.reviewer,"exp",spec_hash=x["digest"],holdout_seed=10,reason="same seed")
        r=self.lab.qualify(self.reviewer,"exp",spec_hash=x["digest"],holdout_seed=11,reason="independent")
        self.assertEqual(r["state"],"qualified")
        with self.assertRaises(Denied):
            self.lab.close(Principal("alpha","review","admin"),"exp",report_hash=r["report_digest"],reason="not independent")
        self.assertFalse(self.lab.close(self.release,"exp",report_hash=r["report_digest"],reason="endorsed")["deployment"])
        restarted=ImprovementLab(Kernel(self.path))
        self.assertEqual(restarted.get(self.admin,"exp")["state"],"endorsed")
        self.kernel.verify(self.admin)

    def test_experiment_self_review_and_cross_tenant(self):
        x=self.lab.propose(self.admin,"exp",scenario(),"fifo","density",seed=10,trials=32)
        with self.assertRaises(Denied):
            self.lab.qualify(self.admin,"exp",spec_hash=x["digest"],holdout_seed=11,reason="self")
        with self.assertRaises(Denied):
            self.lab.get(self.other,"exp")

    def test_experiment_rejected_cannot_endorse(self):
        x=self.lab.propose(self.manager,"exp",scenario(),"density","fifo",seed=10,trials=32)
        r=self.lab.qualify(self.reviewer,"exp",spec_hash=x["digest"],holdout_seed=11,reason="checked")
        self.assertEqual(r["state"],"rejected")
        with self.assertRaises(Conflict):
            self.lab.close(self.release,"exp",report_hash=r["report_digest"],reason="reject")

    def test_concurrent_review_has_single_winner(self):
        x=self.lab.propose(self.manager,"exp",scenario(),"fifo","density",seed=10,trials=32)
        def review(seed):
            try:
                return self.lab.qualify(self.reviewer,"exp",spec_hash=x["digest"],holdout_seed=seed,reason="review")["state"]
            except Conflict:
                return "conflict"
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(review,[11,12])),["qualified","conflict"])
        self.kernel.verify(self.admin)

    def test_repair_revalidates_and_publishes_only_exact_claim(self):
        ref,path=self.consolidated()
        self.assertEqual(self.desk.preview(self.admin,path)["state"],"current")
        latest=self.revise(ref)
        scan=self.desk.scan(self.admin)
        self.assertEqual(scan["items"][0]["state"],"repairable")
        x=self.desk.propose(self.manager,"repair",path,reason="same literal quote")
        self.assertEqual(x["spec"]["excerpts"][0]["digest"],latest["digest"])
        r=self.desk.review(self.reviewer,"repair",spec_hash=x["digest"],approve=True,reason="checked")
        self.assertEqual(r["state"],"approved")
        body=json.loads(self.kernel.read(self.agent,path)["body"])
        self.assertEqual(body["excerpts"][0]["quote"],"verified claim")
        self.assertEqual(self.desk.preview(self.admin,path)["state"],"current")
        self.kernel.verify(self.admin)

    def test_repair_abstains_if_claim_changes(self):
        ref,path=self.consolidated()
        self.revise(ref,"different claim")
        self.assertEqual(self.desk.preview(self.admin,path)["state"],"abstain")
        with self.assertRaises(Conflict):
            self.desk.propose(self.manager,"repair",path,reason="unsupported")

    def test_repair_review_race(self):
        ref,path=self.consolidated()
        latest=self.revise(ref)
        x=self.desk.propose(self.manager,"repair",path,reason="same claim")
        self.revise(latest,"verified claim revised again")
        with self.assertRaises(Conflict):
            self.desk.review(self.reviewer,"repair",spec_hash=x["digest"],approve=True,reason="race")

    def test_repair_independent_and_tenant_boundary(self):
        ref,path=self.consolidated()
        self.revise(ref)
        x=self.desk.propose(self.admin,"repair",path,reason="same claim")
        with self.assertRaises(Denied):
            self.desk.review(self.admin,"repair",spec_hash=x["digest"],approve=True,reason="self")
        with self.assertRaises(Conflict):
            self.desk.review(self.other,"repair",spec_hash=x["digest"],approve=True,reason="foreign")

    def test_temporal_reconstruction_at_sealed_boundary(self):
        ref,path=self.consolidated()
        past=self.kernel.snapshot(self.admin)["through"]
        self.revise(ref)
        now=reconstruct(self.kernel,self.reviewer,path)
        before=reconstruct(self.kernel,self.reviewer,path,through=past)
        self.assertTrue(before["eligible_at_cursor"])
        self.assertFalse(now["eligible_at_cursor"])
        self.assertEqual(before["digest"],now["digest"])
        self.assertNotIn("body",before)

    def test_decision_trace_actual_task_dependencies(self):
        self.kernel.submit(self.manager,"first","analyze",{})
        self.kernel.submit(self.manager,"second","analyze",{},dependencies=["first"])
        past=self.kernel.snapshot(self.admin)["through"]
        first=self.kernel.claim(self.agent)
        self.kernel.complete(self.agent,"first",first["fence"],{})
        second=self.kernel.claim(self.agent)
        self.kernel.complete(self.agent,"second",second["fence"],{})
        result=explain_task(self.kernel,self.reviewer,"second")
        self.assertIn({"from":"task:first","to":"task:second","kind":"declared-dependency"},result["edges"])
        self.assertTrue(any(n.get("event")=="task.finish" for n in result["nodes"]))
        old=explain_task(self.kernel,self.reviewer,"second",through=past)
        self.assertFalse(any(n.get("event")=="task.finish" for n in old["nodes"]))
        self.assertTrue(explain_task(self.kernel,self.reviewer,"second",max_nodes=1)["truncated"])
        with self.assertRaises(Denied):
            explain_task(self.kernel,self.agent,"second")

    def test_policy_segment_adversarial_probes_and_expansion(self):
        m=self.manifest()
        x=self.reg.propose(self.admin,m,expected_version=0)
        self.reg.activate(self.reviewer,"worker",version=1,manifest_hash=x["digest"])
        probes=[{"operation":"read","resource":"/company/analyze/allowed/file","expect":True},
                {"operation":"read","resource":"/company/analyze/allowed-extra/file","expect":False}]
        result=evaluate(self.kernel,self.admin,m,probes=probes)
        self.assertTrue(result["passed"])
        expanded=evaluate(self.kernel,self.admin,self.manifest(read=["/company/analyze"]),probes=[])
        self.assertEqual(expanded["changes"]["added"]["read_prefixes"],["/company/analyze"])
        self.assertTrue(effective(self.kernel,self.admin,"worker",operation="read",resource="/company/analyze/allowed/file")["allowed"])
        self.assertFalse(effective(self.kernel,self.admin,"worker",operation="read",resource="/company/analyze/allowed-extra/file")["allowed"])
        Performance(self.kernel).hold(self.reviewer,"worker",reason="test")
        self.assertFalse(effective(self.kernel,self.admin,"worker",operation="read",resource="/company/analyze/allowed/file")["allowed"])

    def test_policy_detects_unregistered_and_cross_crew(self):
        result=evaluate(self.kernel,self.admin,self.manifest(read=["/company/operate"],services=["unregistered"]),probes=[])
        self.assertFalse(result["passed"])
        self.assertEqual({x["code"] for x in result["findings"]},{"registry-or-crew-denied","namespace-denied"})

    def test_stale_after_claim_denies_renew_and_success(self):
        ref=self.memory("/company/analyze/source","claim")
        self.kernel.submit(self.manager,"task","analyze",{"plan_id":"plan","evidence":[{k:v for k,v in ref.items() if k!="quote"}]})
        task=self.kernel.claim(self.agent)
        self.revise(ref)
        with self.assertRaises(Conflict):
            self.kernel.renew(self.agent,"task",task["fence"])
        with self.assertRaises(Conflict):
            self.kernel.complete(self.agent,"task",task["fence"],{})
        self.kernel.complete(self.agent,"task",task["fence"],{},failed=True)
        self.assertEqual(self.kernel.task_status(self.agent,"task")["state"],"failed")

    def test_governance_warning_deterioration(self):
        perf=Performance(self.kernel)
        for i in range(6):
            if i==3:
                self.now+=7*DAY
            tid=f"task{i}"
            self.kernel.submit(self.manager,tid,"analyze",{})
            t=self.kernel.claim(self.agent)
            self.now+=10**9
            self.kernel.complete(self.agent,tid,t["fence"],{})
            perf.review(self.reviewer,tid,quality=95 if i<3 else 75,governance=95 if i<3 else 80,
                        collaboration=90,target_seconds=2,evidence="verified")
        r=signals(self.kernel,self.admin,"worker")
        self.assertIn("quality_deterioration",r["warnings"])
        self.assertIn("governance_deterioration",r["warnings"])
        self.assertFalse(r["prediction"])
        with self.assertRaises(Denied):
            signals(self.kernel,self.agent,"worker")

    def test_task_result_replay_is_revoked_when_source_stales(self):
        ref=self.memory("/company/analyze/source","claim")
        self.kernel.submit(self.manager,"task","analyze",{"plan_id":"plan","evidence":[{k:v for k,v in ref.items() if k!="quote"}]})
        task=self.kernel.claim(self.agent)
        self.kernel.complete(self.agent,"task",task["fence"],{"data":"claim"})
        self.assertEqual(self.kernel.task_status(self.agent,"task")["result"],{"data":"claim"})
        self.revise(ref)
        with self.assertRaises(Conflict):
            self.kernel.task_status(self.agent,"task")
        self.assertEqual(self.kernel.task_status(self.reviewer,"task")["state"],"complete")

    def test_operations_summary_has_tenant_scoped_lifecycle_counts(self):
        self.lab.propose(self.manager,"exp",scenario(),"fifo","density",seed=10,trials=32)
        self.assertEqual(self.kernel.operations(self.admin)["improvements"],{"proposed":1})
        self.assertEqual(self.kernel.operations(self.other)["improvements"],{})

    def test_allocation_has_no_live_budget_mutation(self):
        self.kernel.set_budget(self.admin,"worker",10)
        before=self.kernel.snapshot(self.admin)["digest"]
        allocate([option("work",(1,1))],budget=1,scenario_ids=["good","bad"])
        self.assertEqual(self.kernel.snapshot(self.admin)["digest"],before)

if __name__=="__main__":
    unittest.main()
