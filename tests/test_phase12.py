"""Phase 12: historical evidence, bounded codecs and longitudinal analytics."""
import unittest
import json
import zlib

from file_system import Principal,Denied,Conflict,Invalid,IntegrityError
from file_system.kernel import canonical
from file_system.intelligence_debt import inspect,compare
from file_system.learning_yield import analyze as learning
from file_system.generation_persistence import analyze as persistence,_compare
from file_system.evidence_archive import pack,measure,verify_archive,MAGIC
from file_system.historical_replay import analyze as historical
from file_system.fitness import Fitness
from file_system.lineage import Lineage
from test_phase6 import spec
import test_phase6

NS=10**9


class PhaseTwelve(unittest.TestCase):
    def setUp(self):
        self.f=test_phase6.PhaseSix("runTest")
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.k=self.f.k
        self.a=self.f.admin
        self.r=self.f.reviewer
        self.m=self.f.manager
        self.w=self.f.agent
        self.fitness=Fitness(self.k)

    def advance(self,seconds):
        self.f.now+=seconds*NS

    def seal(self):
        self.k.set_budget(self.a,"clock",1)

    def finish(self,quality=95,review=True):
        task=self.k.claim(self.w)
        self.f.finish(task,quality=quality,review=review)
        return task

    def begin(self):
        self.advance(1)
        return self.fitness.register(self.m,"study","analyze",duration_seconds=60,hypothesis="observational study")

    def end(self,study):
        self.advance(61)
        return self.fitness.evaluate(self.r,"study",spec_hash=study["digest"])

    def test_debt_historical_review_transition(self):
        self.f.plan("p",[spec("a")])
        task=self.finish(review=False)
        before=inspect(self.k,self.a)
        self.assertEqual(before["by_kind"]["missing_task_review"],1)
        self.f.performance.review(self.r,task["task_id"],quality=95,governance=95,collaboration=95,
                                  target_seconds=3,evidence="verified")
        after=inspect(self.k,self.a)
        self.assertNotIn("missing_task_review",after["by_kind"])
        diff=compare(self.k,self.a,before=before["cursor"]["seq"],after=after["cursor"]["seq"])
        self.assertEqual(diff["transitions"]["no_longer_observed"]["count"],1)
        self.assertEqual(inspect(self.k,self.a,through=before["cursor"]["seq"]),before)

    def test_debt_stale_ref_running_and_expiry(self):
        path="/company/analyze/input"
        old=self.f.memory(path,"old")
        self.f.plan("p",[spec("a",evidence=[path])])
        self.k.claim(self.w,lease_seconds=2)
        self.f.memory(path,"new",old["version"])
        self.advance(3)
        self.seal()
        result=inspect(self.k,self.a,crew="analyze")
        self.assertEqual(result["by_kind"]["stale_plan_reference"],1)
        self.assertEqual(result["by_kind"]["expired_lease"],1)
        self.assertEqual(result["by_priority"]["containment"],2)

    def test_debt_scope_and_truncation(self):
        self.k.put(self.a,"/personal/admin/private","body",source="fixture",expected_version=0)
        a=inspect(self.k,self.a)
        r=inspect(self.k,self.r)
        self.assertEqual(a["by_kind"]["knowledge_not_current"],1)
        self.assertNotIn("knowledge_not_current",r["by_kind"])
        self.assertNotIn("/personal/admin/private",str(r))
        self.k.set_budget(self.f.other,"clock",1)
        self.assertEqual(inspect(self.k,self.f.other)["total"],0)
        with self.assertRaises(Denied):
            inspect(self.k,self.w)
        with self.assertRaises(Invalid):
            inspect(self.k,self.a,limit=0)

    def test_budgeted_triage_preserves_priority_and_deferrals(self):
        from file_system.intelligence_debt import triage
        self.f.plan("plan",[spec("a"),spec("b")])
        self.finish(review=False)
        self.k.claim(self.w,lease_seconds=2)
        self.advance(3)
        self.seal()
        result=triage(self.k,self.a,costs={"expired_lease":3,"missing_task_review":1},budget=3)
        self.assertEqual(result["selected_by_priority"],{"containment":1})
        self.assertEqual(result["deferred_by_priority"],{"review":1})
        self.assertFalse(result["execution"])
        with self.assertRaises(Invalid):
            triage(self.k,self.a,costs={"expired_lease":3},budget=3)

    def test_debt_terminal_lineage_review_gap(self):
        self.f.start()
        self.f.rsi.stop(self.f.promoter,"rollout",reason="controlled stop")
        report=inspect(self.k,self.a)
        self.assertEqual(report["by_kind"]["missing_accepted_retrospective"],1)
        lineage=Lineage(self.k)
        x=lineage.propose(self.m,"retro","rollout")
        lineage.review(Principal("alpha","independent","reviewer"),"retro",spec_hash=x["digest"],accept=True,reason="reviewed")
        self.assertNotIn("missing_accepted_retrospective",inspect(self.k,self.a)["by_kind"])

    def test_learning_prior_reviewed_use_and_new_pins(self):
        known="/company/analyze/known"
        a="/company/analyze/a"
        b="/company/analyze/b"
        for path in (known,a,b):
            self.f.memory(path,path)
        self.f.plan("base",[spec("a",evidence=[known]),spec("b"),spec("c")])
        for _ in range(3):
            self.finish()
        study=self.begin()
        self.f.plan("candidate",[spec("a",evidence=[a]),spec("b",evidence=[b]),
                                 spec("c",evidence=[known]),spec("d",evidence=[known])])
        self.finish(quality=80)
        self.finish(quality=80)
        self.finish(quality=95)
        self.finish(quality=95)
        self.end(study)
        result=learning(self.k,self.a,"study")
        self.assertEqual(result["classifications"],{"first_use":2,"reused":2})
        self.assertEqual(result["contrast"]["standardized_differences"]["quality"],{"numerator":15,"denominator":1})
        self.assertTrue(result["whole_window_supported"])
        self.assertNotIn(known,str(result))
        with self.assertRaises(Denied):
            learning(self.k,self.f.other,"study")

    def test_learning_late_review_not_prior_support(self):
        path="/company/analyze/known"
        self.f.memory(path,"knowledge")
        self.f.plan("base",[spec("a",evidence=[path]),spec("b"),spec("c")])
        old=self.finish(review=False)
        self.finish()
        self.finish()
        study=self.begin()
        self.f.plan("candidate",[spec("a",evidence=[path]),spec("b",evidence=[path]),spec("c",evidence=[path])])
        first=self.k.claim(self.w)
        self.f.performance.review(self.r,old["task_id"],quality=95,governance=95,collaboration=95,
                                  target_seconds=3,evidence="late support")
        self.f.finish(first)
        self.finish()
        self.finish()
        self.end(study)
        result=learning(self.k,self.a,"study")
        self.assertEqual(result["labels"][0]["classification"],"first_use")
        self.assertEqual(result["labels"][1]["classification"],"reused")
        self.assertEqual(result["contrast"]["disposition"],"abstain")

    def test_learning_new_revision_not_reused(self):
        path="/company/analyze/known"
        old=self.f.memory(path,"old")
        self.f.plan("base",[spec("a",evidence=[path]),spec("b"),spec("c")])
        for _ in range(3):
            self.finish()
        self.f.memory(path,"new",old["version"])
        study=self.begin()
        self.f.plan("candidate",[spec("a",evidence=[path]),spec("b"),spec("c")])
        for _ in range(3):
            self.finish()
        self.end(study)
        result=learning(self.k,self.a,"study")
        self.assertEqual(result["labels"][0]["classification"],"first_use")
        self.assertEqual(result["classifications"]["no_pins"],2)
        self.assertFalse(result["whole_window_supported"])

    def test_archive_roundtrip_and_tenant_isolation(self):
        self.f.memory("/company/analyze/input","fixture")
        self.f.baseline()
        blob,report=pack(self.k,self.a)
        verified=verify_archive(self.a,blob,expected_head=report["head"])
        self.assertEqual(verified["state_digest"],report["state_digest"])
        self.assertEqual(measure(self.k,self.a)["archive_digest"],report["archive_digest"])
        self.assertTrue(report["sensitive_unencrypted"])
        self.assertFalse(report["live_data_removed"])
        with self.assertRaises(Invalid):
            verify_archive(self.f.other,blob,expected_head=report["head"])
        with self.assertRaises(Denied):
            pack(self.k,self.r)

    def test_archive_historical_head_and_tamper(self):
        self.f.memory("/company/analyze/input","old")
        blob,report=pack(self.k,self.a)
        self.f.baseline()
        next_blob,next_report=pack(self.k,self.a)
        self.assertEqual(pack(self.k,self.a,through=report["head"]["seq"])[0],blob)
        with self.assertRaises(IntegrityError):
            verify_archive(self.a,blob,expected_head=next_report["head"])
        with self.assertRaises(IntegrityError):
            verify_archive(self.a,blob+b"trailing",expected_head=report["head"])
        data=json.loads(zlib.decompress(next_blob[len(MAGIC):]))
        data["events"][0][2]="changed"
        changed=MAGIC+zlib.compress(canonical(data).encode())
        with self.assertRaises(IntegrityError):
            verify_archive(self.a,changed,expected_head=next_report["head"])

    def test_archive_invalid_dictionary_reference(self):
        self.seal()
        blob,report=pack(self.k,self.a)
        data=json.loads(zlib.decompress(blob[len(MAGIC):]))
        data["journal"][0][4]=len(data["dictionary"])
        corrupted=MAGIC+zlib.compress(canonical(data).encode())
        with self.assertRaises(IntegrityError):
            verify_archive(self.a,corrupted,expected_head=report["head"])

    def test_archive_journal_tamper_rejected(self):
        self.seal()
        blob,report=pack(self.k,self.a)
        data=json.loads(zlib.decompress(blob[len(MAGIC):]))
        item=json.loads(data["dictionary"][0])
        item["remaining"]=999
        data["dictionary"][0]=canonical(item)
        changed=MAGIC+zlib.compress(canonical(data).encode())
        with self.assertRaises(IntegrityError):
            verify_archive(self.a,changed,expected_head=report["head"])

    def test_archive_expansion_bound(self):
        self.seal()
        _,report=pack(self.k,self.a)
        import file_system.evidence_archive as archive
        from unittest.mock import patch
        data=MAGIC+zlib.compress(b"x"*10000)
        with patch.object(archive,"MAX_RAW",1024):
            with self.assertRaises(Conflict):
                verify_archive(self.a,data,expected_head=report["head"])

    def test_persistence_pending_and_rolled_back_abstain(self):
        self.f.start()
        report=persistence(self.k,self.a,"analyze")
        self.assertEqual(report["pending_generations"],[1])
        self.assertEqual(report["disposition"],"abstain")
        self.f.rsi.stop(self.f.promoter,"rollout",reason="controlled")
        report=persistence(self.k,self.a,"analyze")
        self.assertFalse(report["complete_generation_support"])

    def test_persistence_real_three_generations(self):
        previous=None
        for i in range(3):
            self.f.plan(f"baseline-{i}",[spec("a"),spec("b"),spec("c")])
            for _ in range(3):
                self.finish(quality=90)
            self.f.experiment(f"exp-{i}")
            rid=f"rollout-{i}"
            x=self.f.rsi.start(self.a,rid,f"exp-{i}","analyze",canary_claims=3,promoted_claims=3,predecessor=previous)
            self.f.plan(f"canary-{i}",[spec("a"),spec("b"),spec("c")])
            for _ in range(3):
                self.finish()
            status=self.f.rsi.status(self.a,rid)
            self.f.rsi.promote(self.f.promoter,rid,spec_hash=x["digest"],observation_hash=status["observation_digest"])
            self.f.plan(f"promoted-{i}",[spec("a"),spec("b"),spec("c")])
            for _ in range(3):
                self.finish()
            self.assertEqual(self.f.rsi.status(self.a,rid)["state"],"completed")
            previous=rid
        result=persistence(self.k,self.a,"analyze")
        self.assertTrue(result["complete_generation_support"])
        self.assertEqual(result["disposition"],"repeated_observed_positive_deltas")
        self.assertEqual(result["generations"][0]["standardized_delta"]["quality"],{"numerator":5,"denominator":1})

    def test_replay_fixed_outcome_budget_sensitivity(self):
        self.f.baseline()
        study=self.begin()
        self.f.plan("candidate",[spec("a",1),spec("b",20),spec("c",5)])
        for _ in range(3):
            self.finish()
        self.end(study)
        result=historical(self.k,self.a,"study",budget=1)
        self.assertEqual(result["disposition"],"fixed_historical_outcome_replay")
        self.assertEqual(result["deltas"]["value"],19)
        with self.assertRaises(Invalid):
            historical(self.k,self.a,"study",candidate="risk-adjusted")
        self.assertFalse(result["execution"])

    def test_recovery_tournament_explicit_constraints(self):
        from file_system.recovery_tournament import compare as tournament
        result=tournament(self.a,cadences=[2,5,8],max_worst_delay_seconds=1)
        self.assertEqual(result["fixture_executions"],36)
        self.assertEqual(result["frontier"],[2])
        self.assertTrue(all(row["all_safety_checks_passed"] for row in result["rows"]))
        self.assertFalse(result["execution"])
        with self.assertRaises(Invalid):
            tournament(self.a,cadences=[2,2])

    def test_replay_incomplete_population_abstains(self):
        self.f.baseline()
        study=self.begin()
        self.f.plan("candidate",[spec("a"),spec("b"),spec("c")])
        self.finish(review=False)
        self.finish()
        self.finish()
        self.end(study)
        result=historical(self.k,self.a,"study")
        self.assertEqual(result["disposition"],"abstain")
        self.assertNotIn("candidate",result)


if __name__=="__main__":
    unittest.main()
