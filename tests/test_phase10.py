"""Phase 10 evidence boundaries, abstention, independence and replay."""
import tempfile
import unittest
from pathlib import Path
from fractions import Fraction

from file_system import Kernel, Principal, Denied, Conflict, Invalid
from file_system.lineage import Lineage
from file_system.decision_regret import analyze, cohort
from file_system.knowledge_survival import inspect, survival_curve
from file_system.fitness import Fitness, _compare
from file_system.projection import verify
import test_phase6
from test_phase6 import spec

NS = 10**9


class PhaseTen(unittest.TestCase):
    def setUp(self):
        # Reuse fixture helpers without inheriting its test methods.
        self.f = test_phase6.PhaseSix("runTest")
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.k = self.f.k
        self.a = self.f.admin
        self.m = self.f.manager
        self.r = self.f.reviewer
        self.agent = self.f.agent
        self.lineage = Lineage(self.k)
        self.fitness = Fitness(self.k)
        self.retrospective = Principal("alpha","retrospective","reviewer","oversight")

    def advance(self, seconds):
        self.f.now += seconds*NS

    def seal(self):
        self.k.set_budget(self.a,"clock",10)

    def claim_finish(self, quality=95, review=True):
        task = self.k.claim(self.agent)
        self.f.finish(task,quality=quality,review=review)
        return task

    def test_terminal_history_survives_late_task_review(self):
        self.f.start()
        self.f.plan("canary",[spec("a")])
        task = self.k.claim(self.agent)
        self.f.rsi.stop(self.f.promoter,"rollout",reason="controlled stop")
        first = self.lineage.propose(self.m,"retro","rollout")
        terminal = first["spec"]["terminal"]
        self.assertEqual(terminal["stage"]["canary"]["unreviewed"],1)
        self.f.finish(task)
        report = self.lineage.review(self.retrospective,"retro",spec_hash=first["digest"],accept=True,reason="reviewed exact historical evidence")
        self.assertEqual(report["report"]["terminal_digest"],first["spec"]["terminal_digest"])
        history = self.lineage.history(self.a,"analyze")
        self.assertEqual(history["generations"][0]["terminal_digest"],first["spec"]["terminal_digest"])
        self.assertEqual(self.lineage.status(self.a,"retro")["spec"]["terminal"],terminal)

    def test_predecessor_review_and_fresh_baseline_gate(self):
        self.f.start()
        self.f.rsi.stop(self.f.promoter,"rollout",reason="controlled stop")
        x = self.lineage.propose(self.m,"retro","rollout")
        with self.assertRaises(Denied):
            self.lineage.review(self.a,"retro",spec_hash=x["digest"],accept=True,reason="self review forbidden")
        self.lineage.review(self.retrospective,"retro",spec_hash=x["digest"],accept=True,reason="independent")
        self.f.experiment("exp2")
        with self.assertRaises(Conflict):
            self.f.rsi.start(self.a,"next","exp2","analyze",predecessor="rollout",lineage_review_id="retro")
        self.f.baseline("newbaseline")
        result = self.f.rsi.start(self.a,"next","exp2","analyze",predecessor="rollout",lineage_review_id="retro")
        self.assertEqual(result["generation"],2)
        chain = self.lineage.history(self.a,"analyze")["generations"]
        self.assertEqual(chain[1]["previous_link"],chain[0]["link_digest"])
        self.assertIsNone(chain[1]["terminal_digest"])

    def test_lineage_duplicate_and_cross_tenant(self):
        self.f.start()
        with self.assertRaises(Conflict):
            self.lineage.propose(self.m,"retro","rollout")
        self.f.rsi.stop(self.f.promoter,"rollout",reason="done")
        self.lineage.propose(self.m,"retro","rollout")
        with self.assertRaises(Conflict):
            self.lineage.propose(self.m,"dup","rollout")
        with self.assertRaises(Denied):
            self.lineage.status(self.f.other,"retro")

    def test_decision_capture_actual_claim_and_outcome(self):
        self.f.plan("priority",[spec("a",1,2),spec("b",20,3),spec("c",5,1)])
        task = self.k.claim(self.agent)
        self.assertEqual(task["task_id"],"priority-a")
        report = analyze(self.k,self.a,task["task_id"])
        self.assertEqual(report["opportunity"]["declared_density_gap"],
                         {"numerator":37,"denominator":6})
        self.assertEqual(report["opportunity"]["declared_value_gap"],19)
        self.assertEqual(report["factual"],{})
        self.f.finish(task)
        new = analyze(self.k,self.a,task["task_id"])
        self.assertEqual(report["snapshot_digest"],new["snapshot_digest"])
        self.assertEqual(new["factual"]["task.finish"]["state"],"complete")
        self.assertIsNone(new["counterfactual_outcomes"])
        self.assertEqual(cohort(self.k,self.a,"analyze")["positive_declared_gap"],1)

    def test_decision_excludes_unready_and_stale_evidence(self):
        ref = self.f.memory("/company/analyze/input","original")
        stale = spec("b",40,evidence=[ref["path"]])
        blocked = spec("c",50)
        blocked["depends"] = ["a"]
        self.f.plan("priority",[spec("a",1),stale,blocked])
        self.f.memory("/company/analyze/input","updated",ref["version"])
        task = self.k.claim(self.agent)
        data = analyze(self.k,self.a,task["task_id"])
        self.assertEqual([o["task_id"] for o in data["snapshot"]["options"]],["priority-a"])

    def test_decision_nonplan_and_tenant_are_not_visible(self):
        self.k.submit(self.m,"ordinary","analyze",{},[])
        task = self.k.claim(self.agent)
        with self.assertRaises(Denied):
            analyze(self.k,self.a,task["task_id"])
        self.f.plan("planned",[spec("a")])
        claim = self.k.claim(self.agent)
        with self.assertRaises(Denied):
            analyze(self.k,self.f.other,claim["task_id"])
        with self.assertRaises(Denied):
            analyze(self.k,self.agent,claim["task_id"])

    def test_decision_bound_abstains_without_claim_failure(self):
        self.f.plan("a",[spec("chosen")])
        # Independent ordinary queued tasks push the complete queue past its bound.
        for i in range(128):
            self.k.submit(self.m,f"z-{i:03}","analyze",{},[])
        task = self.k.claim(self.agent)
        report = analyze(self.k,self.a,task["task_id"])
        self.assertEqual(report["snapshot"]["state"],"abstain")
        self.assertEqual(report["snapshot"]["options"],[])
        self.assertNotIn("opportunity",report)

    def test_survival_revisions_and_review_cadence(self):
        path = "/company/analyze/forecast"
        ref = self.f.memory(path,"r0")
        for i in range(5):
            self.advance(2)
            ref = self.f.memory(path,f"r{i+1}",ref["version"])
        self.advance(3)
        self.seal()
        result = inspect(self.k,self.a,paths=[path])
        record = result["findings"][0]
        self.assertEqual(record["episodes"],6)
        self.assertEqual(record["losses"],5)
        self.assertEqual(record["median_ns"],2*NS)
        self.assertTrue(record["review_due"])
        self.assertEqual(record["cause_counts"],{"superseded":5,"censored":1})
        self.assertAlmostEqual(record["curve"][0]["survival"],1/6,places=7)
        self.assertNotIn("r0",str(result))

    def test_survival_expiry_censor_and_sealed_time(self):
        path = "/company/analyze/ttl"
        self.k.put(self.agent,path,"bounded",source="fixture",expected_version=0,ttl_seconds=4)
        self.k.promote(self.r,path,expected_version=1,reason="verified")
        old = inspect(self.k,self.a,paths=[path])
        self.assertEqual(old["findings"][0]["cause_counts"],{"censored":1})
        self.advance(7)
        self.seal()
        current = inspect(self.k,self.a,paths=[path])
        self.assertEqual(current["findings"][0]["median_ns"],4*NS)
        self.assertEqual(current["findings"][0]["cause_counts"],{"expired":1})
        self.assertEqual(old,inspect(self.k,self.a,paths=[path],through=old["cursor"]["seq"]))

    def test_survival_ties_and_input_validation(self):
        curve = survival_curve([{"duration_ns":2,"cause":"censored"},
                                {"duration_ns":2,"cause":"expired"},
                                {"duration_ns":4,"cause":"censored"}])
        self.assertEqual(curve["curve"][0]["at_risk"],3)
        self.assertAlmostEqual(curve["curve"][0]["survival"],2/3,places=7)
        self.assertIsNone(curve["median_ns"])
        self.seal()
        with self.assertRaises(Invalid):
            inspect(self.k,self.a,paths=["/company/analyze/a"]*2)
        with self.assertRaises(Denied):
            inspect(self.k,self.a,paths=["/customers/beta/data"])

    def test_fitness_fixed_horizon_and_positive_outcomes(self):
        self.f.plan("before",[spec("a"),spec("b"),spec("c")])
        for _ in range(3):
            self.claim_finish(quality=82)
        self.advance(1)
        study = self.fitness.register(self.m,"study","analyze",duration_seconds=60,hypothesis="improve assessed quality")
        self.assertEqual(study["spec"]["baseline"]["claims"],3)
        with self.assertRaises(Conflict):
            self.fitness.evaluate(self.r,"study",spec_hash=study["digest"])
        self.f.plan("after",[spec("a"),spec("b"),spec("c")])
        for _ in range(3):
            self.claim_finish(quality=95)
        self.advance(60)
        result = self.fitness.evaluate(self.r,"study",spec_hash=study["digest"])
        self.assertEqual(result["report"]["classification"],"observed_improvement")
        self.assertEqual(result["report"]["differences"]["quality"],{"numerator":13,"denominator":1})
        self.assertFalse(result["report"]["causal"])
        self.assertEqual(self.fitness.status(self.a,"study")["report_digest"],result["report_digest"])
        with self.k.transaction(write=False) as db:
            verify(db,"alpha")

    def test_fitness_missing_review_is_not_discarded(self):
        self.f.baseline()
        self.advance(1)
        study = self.fitness.register(self.m,"study","analyze",duration_seconds=60,hypothesis="complete evidence")
        self.f.plan("candidate",[spec("a"),spec("b"),spec("c")])
        self.claim_finish(review=False)
        self.claim_finish()
        self.claim_finish()
        self.advance(60)
        result = self.fitness.evaluate(self.r,"study",spec_hash=study["digest"])["report"]
        self.assertEqual(result["candidate"]["claims"],3)
        self.assertEqual(result["candidate"]["missing_review"],1)
        self.assertFalse(result["eligible_for_review"])
        self.assertIn("candidate_incomplete_evidence",result["reasons"])

    def test_fitness_late_reviews_cannot_repair_window(self):
        self.f.baseline()
        self.advance(1)
        study = self.fitness.register(self.m,"study","analyze",duration_seconds=60,hypothesis="bounded horizon")
        self.f.plan("candidate",[spec("a"),spec("b"),spec("c")])
        task = self.claim_finish(review=False)
        self.claim_finish()
        self.claim_finish()
        self.advance(60)
        self.f.performance.review(self.r,task["task_id"],quality=100,governance=100,
                                  collaboration=100,target_seconds=3,evidence="late")
        result = self.fitness.evaluate(self.r,"study",spec_hash=study["digest"])["report"]
        self.assertEqual(result["candidate"]["missing_review"],1)

    def test_fitness_independence_and_pending_uniqueness(self):
        self.f.baseline()
        self.advance(1)
        study = self.fitness.register(self.a,"study","analyze",duration_seconds=60,hypothesis="test")
        with self.assertRaises(Conflict):
            self.fitness.register(self.m,"second","analyze",duration_seconds=60,hypothesis="duplicate")
        self.advance(61)
        with self.assertRaises(Denied):
            self.fitness.evaluate(self.a,"study",spec_hash=study["digest"])
        with self.assertRaises(Denied):
            self.fitness.status(self.f.other,"study")

    def test_fitness_rejects_clock_regression(self):
        self.f.baseline()
        self.advance(-2)
        self.seal()
        self.advance(3)
        with self.assertRaises(Conflict):
            self.fitness.register(self.m,"study","analyze",duration_seconds=60,hypothesis="test")

    def test_research_diagnostics_abstains_and_surfaces_gaps(self):
        from file_system.research_diagnostics import diagnose
        self.f.start()
        self.f.rsi.stop(self.f.promoter,"rollout",reason="controlled stop")
        report = diagnose(self.k,self.a,"analyze")
        self.assertEqual(report["trend"],"insufficient_comparable_generations")
        self.assertIn("recovery_review",{r["kind"] for r in report["recommendations"]})
        self.assertIn("independent_retrospective",{r["kind"] for r in report["recommendations"]})
        self.assertIn("fitness_baseline",{r["kind"] for r in report["recommendations"]})
        self.assertFalse(report["execution"])

    def test_comparison_uses_exact_denominators(self):
        base = {"claims":3,"success":3,"missing_finish":0,"missing_review":0,
                "metric_sums":dict.fromkeys(("quality","reliability","efficiency","governance"),280),
                "governance_incidents":[]}
        candidate = {**base,"claims":4,"success":4,"metric_sums":dict.fromkeys(base["metric_sums"],373)}
        result = _compare(base,candidate,3)
        self.assertEqual(result["classification"],"regression_or_guardrail")
        self.assertEqual(result["differences"]["quality"],{"numerator":-1,"denominator":12})

if __name__ == "__main__":
    unittest.main()
