"""Prospective RSI research, recovery drills and temporal evidence boundaries."""
import copy
import json
import unittest

from file_system import Principal,Denied,Conflict,Invalid,IntegrityError
from file_system.forecast import Forecast,HORIZON
from file_system.shadow_study import ShadowStudy,_summarize,MODELS
from file_system.resilience_lab import RecoveryDrill,run_case,CASES
from file_system.research_portfolio import ResearchPortfolio,KINDS
from file_system.recovery_genome import RecoveryGenome
from file_system.temporal_intelligence import compare
from file_system.consolidation import Consolidation
from file_system.planner import Planner
from file_system.healing import Healing
from file_system.vibe import Performance
from file_system.restore import rebuild
import test_phase8
import test_phase6

class ShadowTests(test_phase8.Fixture):
    def setUp(self):
        super().setUp()
        self.study=ShadowStudy(self.k)
        self.forecast=Forecast(self.k)
        self.evaluator=Principal("alpha","evaluator","reviewer")

    def register(self):
        x=self.study.register(self.manager,"study","analyze",cohorts=3,min_samples=24)
        self.study.approve(self.reviewer,"study",spec_hash=x["digest"])
        return x

    def cohort(self,index,n=8):
        tasks=[self.submit(f"task-{index}-{j}") for j in range(n)]
        x=self.forecast.capture(self.manager,f"batch-{index}","analyze")
        for task in tasks:
            self.finish(task)
        self.now+=HORIZON
        self.forecast.settle(self.reviewer,f"batch-{index}",spec_hash=x["digest"])
        return x

    def test_fixed_challengers_prospective_membership(self):
        study=self.register()
        with self.assertRaises(Conflict):
            self.study.register(self.manager,"other-study","analyze")
        with self.assertRaises(Conflict):
            self.study.close(self.evaluator,"study",spec_hash=study["digest"],reason="early")
        batches=[self.cohort(i) for i in range(3)]
        for i,b in enumerate(batches):
            self.assertEqual(b["spec"]["shadow"]["ordinal"],i+1)
            self.assertEqual(set(b["spec"]["shadow"]["predictions"][0]["predictions_ppm"]),set(MODELS))
            self.assertEqual(b["spec"]["training_samples"],i*8)
        self.assertEqual(len(self.study.status(self.admin,"study")["members"]),3)
        fourth=self.cohort(3)
        self.assertNotIn("shadow",fourth["spec"])
        with self.assertRaises(Denied):
            self.study.close(self.reviewer,"study",spec_hash=study["digest"],reason="self review")
        result=self.study.close(self.evaluator,"study",spec_hash=study["digest"],reason="complete prospective comparison")
        self.assertEqual(result["report"]["samples"],24)
        self.assertEqual(result["report"]["settled_cohorts"],3)
        self.assertIn(result["state"],{"qualified","rejected"})
        with self.assertRaises(Conflict):
            self.study.close(self.evaluator,"study",spec_hash=study["digest"],reason="resample")
        self.k.verify(self.admin)

    def test_invalidated_cohort_and_expiry_cannot_qualify(self):
        study=self.register()
        task=self.submit("a")
        x=self.forecast.capture(self.manager,"batch","analyze")
        self.now-=1
        self.finish(task)
        self.now+=HORIZON+1
        self.forecast.invalidate(self.reviewer,"batch",spec_hash=x["digest"])
        self.now=study["spec"]["expires_ns"]+1
        report=self.study.close(self.evaluator,"study",spec_hash=study["digest"],reason="expired incomplete")
        self.assertEqual(report["state"],"rejected")
        self.assertTrue(report["report"]["incomplete_enrollment"])
        self.assertEqual(report["report"]["cohorts"][0]["state"],"invalidated")
        self.k.verify(self.admin)

    def test_unapproved_study_excluded_and_cross_tenant(self):
        x=self.study.register(self.manager,"study","analyze")
        with self.assertRaises(Denied):
            self.study.approve(Principal("alpha","manager","admin"),"study",spec_hash=x["digest"])
        b=self.cohort(0)
        self.assertNotIn("shadow",b["spec"])
        with self.assertRaises(Denied):
            self.study.status(self.other,"study")

    def test_harmful_cohort_blocks_average_improvement(self):
        def errors(v):
            return {name:(100 if name=="incumbent" else v if name=="shrink-2" else 110) for name in MODELS}
        batches=[{"state":"settled","samples":10,"errors":errors(v)} for v in (10,10,101)]
        self.assertIsNone(_summarize(batches,24)["recommended_challenger"])
        batches[-1]["errors"]=errors(99)
        self.assertEqual(_summarize(batches,24)["recommended_challenger"],"shrink-2")

    def test_witnessed_rebuild_includes_study_members(self):
        self.register()
        self.cohort(0)
        destination=self.folder/"copy.db"
        key=b"w"*32
        checkpoint=self.k.checkpoint(self.admin,key)
        report=rebuild(self.path,destination,self.admin,checkpoint=checkpoint,key=key)
        self.assertEqual(report["rows"]["shadow_members"],1)
        self.assertEqual(report["rows"]["shadow_studies"],1)

class DrillTests(test_phase8.Fixture):
    def test_all_real_runtime_drills(self):
        for case in CASES:
            result=run_case(case,0)
            self.assertTrue(result["passed"],result)
            self.assertTrue(result["checks"]["ledger_and_projection_verified"])

    def test_independent_drill_and_no_live_effect(self):
        drill=RecoveryDrill(self.k)
        x=drill.register(self.manager,"drill",variants=2)
        with self.assertRaises(Denied):
            drill.evaluate(Principal("alpha","manager","admin"),"drill",spec_hash=x["digest"],reason="self")
        y=drill.evaluate(self.reviewer,"drill",spec_hash=x["digest"],reason="qualification")
        self.assertEqual(y["state"],"qualified")
        self.assertEqual(len(y["report"]["results"]),10)
        self.assertGreater(y["report"]["assertions"],40)
        self.assertEqual(self.k.operations(self.admin)["tasks"],{})
        self.assertEqual(self.k.operations(self.admin)["effects"],{})
        with self.assertRaises(Conflict):
            drill.evaluate(self.reviewer,"drill",spec_hash=x["digest"],reason="repeat")
        self.k.verify(self.admin)

    def test_rsi_release_binds_drill_evidence(self):
        f=test_phase6.PhaseSix()
        f.setUp()
        self.addCleanup(f.doCleanups)
        drill=RecoveryDrill(f.k)
        x=drill.register(f.manager,"drill",variants=2)
        y=drill.evaluate(f.reviewer,"drill",spec_hash=x["digest"],reason="test")
        f.start(drill_id="drill")
        spec=f.rsi.status(f.admin,"rollout")["spec"]
        self.assertEqual(spec["recovery_drill"]["report_digest"],y["report_digest"])
        f.k.verify(f.admin)

class TemporalTests(test_phase8.Fixture):
    def head(self):
        return self.k.verify(self.admin)["seq"]

    def source(self):
        path="/company/analyze/source"
        self.k.put(self.agent,path,"source v1",source="fixture",expected_version=0)
        self.k.promote(self.reviewer,path,expected_version=1,reason="review")
        return path

    def test_transitive_knowledge_invalidation_and_active_plan(self):
        path=self.source()
        row=self.k.read(self.agent,path)
        dest="/company/analyze/consolidated/derived"
        c=Consolidation(self.k)
        x=c.propose(self.agent,"derive",dest,expected_version=0,title="derived",
                    excerpts=[{"path":path,"version":row["version"],"digest":row["digest"],"quote":"source v1"}])
        c.review(self.reviewer,"derive",spec_hash=x["digest"],approve=True,reason="review")
        planner=Planner(self.k)
        spec=test_phase6.spec("a",evidence=[dest])
        plan=planner.propose(self.manager,"p",[spec],budget=1)
        planner.approve(self.reviewer,"p",spec_hash=plan["spec_hash"])
        planner.commit(self.manager,"p",spec_hash=plan["spec_hash"])
        before=self.head()
        self.now+=10
        self.k.put(self.agent,path,"source v2",source="fixture",expected_version=2)
        after=self.head()
        result=compare(self.k,self.admin,[path],before=before,after=after)
        self.assertEqual(result["visible_descendants"],1)
        self.assertEqual(result["affected_task_count"],1)
        derived=next(x for x in result["changes"] if x["path"]==dest)
        self.assertEqual(derived["before"]["freshness"],"current")
        self.assertEqual(derived["after"]["freshness"],"source_revision_changed")
        self.assertNotIn("source v2",json.dumps(result))
        self.assertEqual(self.k.verify(self.admin)["seq"],after)

    def test_expiry_without_content_change(self):
        path="/company/analyze/a"
        self.k.put(self.agent,path,"short lived",source="fixture",expected_version=0,ttl_seconds=1)
        self.k.promote(self.reviewer,path,expected_version=1,reason="review")
        before=self.head()
        self.now+=2*10**9
        self.k.set_budget(self.admin,"worker",1)
        after=self.head()
        result=compare(self.k,self.admin,[path],before=before,after=after)
        self.assertEqual(result["changes"][0]["transition"],"freshness_changed")
        self.assertEqual(result["changes"][0]["after"]["freshness"],"expired")

    def test_cursor_and_authorization(self):
        path=self.source()
        before=self.head()
        self.k.set_budget(self.admin,"worker",1)
        after=self.head()
        with self.assertRaises(Denied):
            compare(self.k,self.reviewer,["/personal/admin/private"],before=before,after=after)
        with self.assertRaises(Conflict):
            compare(self.k,self.admin,[path],before=after,after=before)
        with self.assertRaises(Conflict):
            compare(self.k,self.other,[path],before=before,after=after)

class PortfolioTests(test_phase8.Fixture):
    def setUp(self):
        super().setUp()
        self.portfolio=ResearchPortfolio(self.k)
        self.costs=dict.fromkeys(KINDS,2)

    def test_independent_evidence_bound_research_endorsement(self):
        t=self.submit("a")
        self.finish(t)
        x=self.portfolio.propose(self.manager,"portfolio",["analyze"],budget=4,costs=self.costs)
        self.assertEqual(set(x["spec"]["allocation"]["selected"]),{"analyze-forecast","analyze-reviews"})
        with self.assertRaises(Denied):
            self.portfolio.review(Principal("alpha","manager","admin"),"portfolio",spec_hash=x["digest"],accept=True,reason="self")
        y=self.portfolio.review(self.reviewer,"portfolio",spec_hash=x["digest"],accept=True,reason="approved estimates")
        self.assertEqual(y["state"],"endorsed")
        self.assertFalse(y["execution"])
        self.assertEqual(self.k.operations(self.admin)["budget_remaining"],0)
        self.k.verify(self.admin)

    def test_stale_opportunity_rejected(self):
        t=self.submit("a")
        self.finish(t)
        x=self.portfolio.propose(self.manager,"portfolio",["analyze"],budget=4,costs=self.costs)
        Performance(self.k).review(self.reviewer,"a",quality=90,governance=90,collaboration=90,target_seconds=1,evidence="actual")
        with self.assertRaises(Conflict):
            self.portfolio.review(self.reviewer,"portfolio",spec_hash=x["digest"],accept=True,reason="stale")
        self.assertEqual(self.portfolio.status(self.admin,"portfolio")["state"],"proposed")

    def test_budget_and_cost_validation(self):
        x=self.portfolio.propose(self.manager,"zero",["analyze"],budget=0,costs=self.costs)
        self.assertEqual(x["spec"]["allocation"]["selected"],[])
        with self.assertRaises(Invalid):
            self.portfolio.propose(self.manager,"invalid",["analyze"],budget=2,costs={})

class GenomeTests(test_phase8.Fixture):
    def setUp(self):
        super().setUp()
        self.genome=RecoveryGenome(self.k)
        self.curator=Principal("alpha","curator","orchestrator")
        self.approver=Principal("alpha","approver","reviewer")
        drill=RecoveryDrill(self.k)
        x=drill.register(self.manager,"drill",variants=2)
        drill.evaluate(self.reviewer,"drill",spec_hash=x["digest"],reason="qualified")

    def recover(self,name):
        self.submit(name,lease=1)
        self.now+=2*10**9
        result=Healing(self.k).sweep(self.admin)
        id=result["actions"][0]["incident_id"]
        t=self.k.claim(self.agent)
        self.finish(t)
        Performance(self.k).review(self.reviewer,name,quality=95,governance=95,collaboration=95,target_seconds=5,evidence="verified")
        item=next(x for x in Healing(self.k).list(self.admin)["items"] if x["incident_id"]==id)
        Healing(self.k).verify_recovery(self.reviewer,id,evidence_hash=item["digest"])
        # A later close overwrites live resolution; the genome must recover the
        # sealed original proof rather than trust the generic close label.
        Healing(self.k).close(self.reviewer,id,evidence_hash=item["digest"],reason="closed")

    def test_genome_requires_distinct_verified_recoveries_and_abstains_on_change(self):
        for name in ("a","b"):
            self.recover(name)
        with self.assertRaises(Conflict):
            self.genome.propose(self.curator,"genome","analyze",attempt=1,drill_id="drill")
        self.recover("c")
        x=self.genome.propose(self.curator,"genome","analyze",attempt=1,drill_id="drill")
        self.assertEqual(x["spec"]["evidence"]["distinct_verified"],3)
        y=self.genome.review(self.approver,"genome",spec_hash=x["digest"],accept=True,reason="verified analogues")
        self.assertEqual(y["state"],"qualified")
        self.assertEqual(self.genome.status(self.admin,"genome")["disposition"],"advisory_current")
        self.submit("d",lease=1)
        self.now+=2*10**9
        Healing(self.k).sweep(self.admin)
        self.assertEqual(self.genome.status(self.admin,"genome")["disposition"],"abstain")
        self.k.verify(self.admin)
