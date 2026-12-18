"""Historical experience, bounded review portfolios and paired fixture evidence."""
import unittest

from file_system import Principal,Denied,Conflict,Invalid,IntegrityError
from file_system.healing import Healing
from file_system.incident_experience import inspect
from file_system.maintenance import preview,Maintenance,optimize
from file_system.fitness import Fitness
from file_system.fitness_attribution import analyze
from file_system.recovery_cadence import compare
from file_system.consolidation import Consolidation
from file_system.projection import verify
from test_phase6 import spec
import test_phase6

NS=10**9


class PhaseEleven(unittest.TestCase):
    def setUp(self):
        self.f=test_phase6.PhaseSix("runTest")
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.k=self.f.k
        self.a=self.f.admin
        self.r=self.f.reviewer
        self.m=self.f.manager
        self.w=self.f.agent
        self.heal=Healing(self.k)
        self.maintenance=Maintenance(self.k)
        self.fitness=Fitness(self.k)

    def advance(self,seconds):
        self.f.now+=seconds*NS

    def seal(self):
        self.k.set_budget(self.a,"clock",1)

    def expire(self,id):
        self.k.submit(self.m,id,"analyze",{},[])
        claim=self.k.claim(self.w,lease_seconds=2)
        self.advance(3)
        actions=self.heal.sweep(self.a)["actions"]
        incident=next(x["incident_id"] for x in actions if x.get("task_id")==id)
        return claim,incident

    def verify_recovery(self,id,incident):
        claim=self.k.claim(self.w)
        self.assertEqual(claim["task_id"],id)
        self.f.finish(claim)
        record=next(x for x in self.heal.list(self.a)["items"] if x["incident_id"]==incident)
        self.heal.verify_recovery(self.r,incident,evidence_hash=record["digest"])
        return record["digest"]

    def test_incident_history_and_closure_preserve_recovery(self):
        _,incident=self.expire("task")
        historic=inspect(self.k,self.a,horizon_seconds=2)
        self.assertEqual(historic["total"]["unverified_retry_incidents"],1)
        checksum=self.verify_recovery("task",incident)
        recovered=inspect(self.k,self.a,horizon_seconds=2)
        self.assertEqual(recovered["total"]["verified_recoveries"],1)
        self.heal.close(self.r,incident,evidence_hash=checksum,reason="closed")
        self.advance(4)
        self.seal()
        latest=inspect(self.k,self.a,horizon_seconds=2)
        self.assertEqual(latest["total"]["recovered_within_horizon"],1)
        self.assertEqual(latest["total"]["closed_without_verified_recovery"],0)
        self.assertEqual(latest["records"][0]["recovery"],recovered["records"][0]["recovery"])
        self.assertEqual(inspect(self.k,self.a,through=historic["cursor"]["seq"],horizon_seconds=2),historic)

    def test_incident_unresolved_cohort_kept_in_denominator(self):
        _,incident=self.expire("first")
        self.verify_recovery("first",incident)
        self.advance(3)
        self.expire("second")
        self.advance(5)
        self.seal()
        result=inspect(self.k,self.a,horizon_seconds=3)
        self.assertEqual(result["total"]["horizon_fraction"],{"numerator":1,"denominator":2})
        self.assertEqual(result["total"]["time_to_verified_recovery"]["losses"],1)
        self.assertEqual(result["total"]["unverified_retry_incidents"],1)

    def test_repeated_incidents_dont_inflate_distinct_task_support(self):
        _,first=self.expire("task")
        second_claim=self.k.claim(self.w,lease_seconds=2)
        self.advance(3)
        actions=self.heal.sweep(self.a)["actions"]
        second=next(a["incident_id"] for a in actions if a.get("task_id")=="task")
        self.assertNotEqual(first,second)
        self.verify_recovery("task",second)
        record=next(x for x in self.heal.list(self.a)["items"] if x["incident_id"]==first)
        self.heal.verify_recovery(self.r,first,evidence_hash=record["digest"])
        self.advance(10)
        self.seal()
        result=inspect(self.k,self.a,horizon_seconds=10)
        self.assertEqual(result["total"]["verified_recoveries"],2)
        self.assertEqual(result["total"]["mature_distinct_tasks"],1)
        self.assertEqual(result["total"]["recovered_distinct_tasks"],1)

    def test_containment_not_recovery(self):
        self.k.submit(self.m,"parent","analyze",{},[])
        self.k.submit(self.m,"child","analyze",{},["parent"])
        task=self.k.claim(self.w)
        self.k.complete(self.w,task["task_id"],task["fence"],{},failed=True)
        self.heal.sweep(self.a)
        row=self.heal.list(self.a)["items"][0]
        self.heal.close(self.r,row["incident_id"],evidence_hash=row["digest"],reason="contained only")
        report=inspect(self.k,self.a)
        self.assertEqual(report["total"]["closed_without_verified_recovery"],1)
        self.assertEqual(report["total"]["retry_incidents"],0)

    def test_incident_scope_and_bounds(self):
        self.expire("task")
        self.assertEqual(inspect(self.k,self.a,crew="coordinate")["total"]["incidents"],0)
        self.k.set_budget(self.f.other,"clock",1)
        self.assertEqual(inspect(self.k,self.f.other)["total"]["incidents"],0)
        with self.assertRaises(Denied):
            inspect(self.k,self.w)
        with self.assertRaises(Invalid):
            inspect(self.k,self.a,horizon_seconds=0)

    def test_maintenance_unique_coverage_and_no_mutation(self):
        a="/company/analyze/a"
        b="/company/analyze/b"
        ra=self.f.memory(a,"A")
        rb=self.f.memory(b,"B")
        self.f.plan("priority",[spec("one",evidence=[a,b]),spec("two",evidence=[a])])
        self.k.claim(self.w)
        self.f.memory(a,"AA",ra["version"])
        self.f.memory(b,"BB",rb["version"])
        report=preview(self.k,self.a,costs={a:2,b:1},budget=2)
        self.assertEqual(report["allocation"]["selected"],[a])
        self.assertEqual(report["allocation"]["stale_tasks"],["priority-one","priority-two"])
        both=preview(self.k,self.a,costs={a:2,b:1},budget=3)
        self.assertEqual(len(both["allocation"]["stale_tasks"]),2)
        self.assertEqual(self.k.task_status(self.a,"priority-one")["state"],"running")

    def test_maintenance_transitive_exposure(self):
        root="/company/analyze/source"
        child="/company/analyze/consolidated/summary"
        src=self.f.memory(root,"durable fact")
        c=Consolidation(self.k)
        proposal=c.propose(self.w,"c",child,expected_version=0,title="summary",
                          excerpts=[{"path":root,"version":src["version"],"digest":src["digest"],"quote":"durable fact"}])
        c.review(self.r,"c",spec_hash=proposal["digest"],approve=True,reason="verified")
        self.f.plan("use",[spec("a",evidence=[child])])
        self.f.memory(root,"updated",src["version"])
        report=preview(self.k,self.a,costs={root:1},budget=1)
        option=report["options"][0]
        self.assertIn(child,option["visible_related_paths"])
        self.assertEqual(option["stale_tasks"],["use-a"])
        self.assertEqual(report["allocation"]["selected"],[root])

    def test_maintenance_independent_review_and_replay(self):
        path="/company/analyze/missing"
        self.seal()
        p=self.maintenance.propose(self.m,"portfolio",costs={path:1},budget=1)
        with self.assertRaises(Denied):
            self.maintenance.review(Principal("alpha","manager","admin"),"portfolio",spec_hash=p["digest"],accept=True,reason="self")
        result=self.maintenance.review(self.r,"portfolio",spec_hash=p["digest"],accept=True,reason="independent")
        self.assertEqual(result["state"],"reviewed")
        with self.k.transaction(write=False) as db:
            verify(db,"alpha")
        self.assertEqual(self.maintenance.status(self.a,"portfolio")["digest"],p["digest"])
        with self.assertRaises(Denied):
            self.maintenance.status(self.f.other,"portfolio")

    def test_maintenance_stale_proposal_rejected(self):
        path="/company/analyze/source"
        self.seal()
        x=self.maintenance.propose(self.m,"portfolio",costs={path:2},budget=2)
        self.f.memory(path,"new")
        with self.assertRaises(Conflict):
            self.maintenance.review(self.r,"portfolio",spec_hash=x["digest"],accept=True,reason="outdated")

    def test_maintenance_expiry_without_new_seal(self):
        path="/company/analyze/ttl"
        self.k.put(self.w,path,"ttl",source="fixture",expected_version=0,ttl_seconds=5)
        self.k.promote(self.r,path,expected_version=1,reason="ok")
        p=self.maintenance.propose(self.m,"p",costs={path:1},budget=1)
        self.advance(6)
        with self.assertRaises(Conflict):
            self.maintenance.review(self.r,"p",spec_hash=p["digest"],accept=True,reason="expired")

    def test_maintenance_permission_and_no_budget(self):
        self.seal()
        report=preview(self.k,self.a,costs={"/company/analyze/missing":1},budget=0)
        self.assertEqual(report["allocation"]["selected"],[])
        with self.assertRaises(Denied):
            preview(self.k,self.r,costs={"/personal/admin/secret":1},budget=1)
        with self.assertRaises(Invalid):
            preview(self.k,self.a,costs={"/company/analyze/a":True},budget=1)

    def test_maintenance_overlap_exact_tiebreak(self):
        def option(path,cost,stale):
            return {"path":path,"cost":cost,"eligible":True,"running_stale_tasks":[],"stale_tasks":stale,"exposed_tasks":stale}
        rows=[option("a",2,["x","y"]),option("b",1,["x"]),option("c",1,["z"])]
        result=optimize(rows,2)
        self.assertEqual(result["selected"],["b","c"])
        self.assertEqual(result["stale_tasks"],["x","z"])

    def study(self,before,after,quality=95):
        self.f.plan("baseline",before)
        for _ in before:
            self.f.finish(self.k.claim(self.w),quality=80)
        self.advance(1)
        study=self.fitness.register(self.m,"study","analyze",duration_seconds=60,hypothesis="quality improvement")
        self.f.plan("candidate",after)
        for _ in after:
            self.f.finish(self.k.claim(self.w),quality=quality)
        self.advance(61)
        self.fitness.evaluate(self.r,"study",spec_hash=study["digest"])

    def test_attribution_full_profile_overlap(self):
        self.study([spec("a"),spec("b"),spec("c")],[spec("a"),spec("b"),spec("c")])
        report=analyze(self.k,self.a,"study")
        self.assertEqual(report["disposition"],"complete_recorded_profile_overlap")
        self.assertEqual(report["standardized_differences"]["quality"],{"numerator":15,"denominator":1})
        self.assertFalse(report["causal"])

    def test_attribution_partial_overlap_preserves_unmatched(self):
        self.study([spec("a"),spec("b"),spec("c",value=20)],
                   [spec("a"),spec("b"),spec("c",value=30)])
        report=analyze(self.k,self.a,"study")
        self.assertEqual(report["disposition"],"partial_overlap")
        self.assertEqual(report["baseline_unmatched_claims"],1)
        self.assertFalse(report["cohort_wide_comparison"])

    def test_attribution_no_overlap_abstains(self):
        self.study([spec("a"),spec("b"),spec("c")],
                   [spec("a",value=99),spec("b",value=99),spec("c",value=99)])
        report=analyze(self.k,self.a,"study")
        self.assertEqual(report["disposition"],"abstain")
        self.assertEqual(report["standardized_differences"],{})

    def test_transaction_local_plan_cache_validates_each_task(self):
        from file_system.rsi import _plan_step
        import json
        self.f.plan("cache",[spec("a",1),spec("b",2)])
        with self.k.transaction(write=False) as db:
            rows=db.execute("SELECT * FROM tasks WHERE tenant=? ORDER BY task_id",("alpha",)).fetchall()
            cache={}
            self.assertEqual(_plan_step(db,self.w,rows[0],cache=cache)["value"],1)
            self.assertEqual(_plan_step(db,self.w,rows[1],cache=cache)["value"],2)
            self.assertEqual(len(cache),1)
            malformed=dict(rows[1])
            payload=json.loads(malformed["payload"])
            payload["planned_units"]=999
            malformed["payload"]=json.dumps(payload)
            with self.assertRaises(IntegrityError):
                _plan_step(db,self.w,malformed,cache=cache)

    def test_cadence_actual_kernel_paired_tradeoff(self):
        result=compare(self.a,baseline_seconds=8,candidate_seconds=2)
        self.assertEqual(result["comparison"]["worlds"],12)
        self.assertTrue(result["comparison"]["all_safety_checks_passed"])
        self.assertEqual(result["comparison"]["candidate_worst_delay_seconds"],1)
        self.assertEqual(result["comparison"]["baseline_worst_delay_seconds"],7)
        self.assertEqual(result["comparison"]["disposition"],"synthetic_tradeoff")
        self.assertGreater(result["comparison"]["mean_sweep_count_change"]["numerator"],0)
        self.assertFalse(result["execution"])
        with self.assertRaises(Denied):
            compare(self.w,baseline_seconds=8,candidate_seconds=2)
        with self.assertRaises(Invalid):
            compare(self.a,baseline_seconds=2,candidate_seconds=2)

if __name__=="__main__":
    unittest.main()
