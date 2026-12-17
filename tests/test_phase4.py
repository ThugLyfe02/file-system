"""Integration tests for document-derived governance, learning and federation."""
import concurrent.futures
import json
from pathlib import Path
import tempfile
import unittest
from file_system import Kernel,Principal,Denied,Conflict,Invalid,IntegrityError
from file_system.manifest import Registry
from file_system.vibe import Performance,strategic_intake
from file_system.consolidation import Consolidation
from file_system.freshness import report
from file_system.capability import CapabilityBroker
from file_system.gateway import Gateway,local_services,Service
from file_system.inference import InferenceBroker
from file_system.federation import Federation
from file_system.planner import Planner

METRICS=dict.fromkeys(("quality","reliability","efficiency","governance","collaboration"),95)

class PhaseFour(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.now=10**15
        self.k=Kernel(Path(self.folder.name)/"state.db",clock=lambda:self.now)
        self.admin=Principal("alpha","admin","admin")
        self.review=Principal("alpha","review","reviewer","oversight")
        self.agent=Principal("alpha","worker","agent","analyze")
        self.peer=Principal("alpha","peer","agent","analyze")
        self.other=Principal("beta","worker","agent","analyze")
        self.manager=Principal("alpha","manager","orchestrator","coordinate")
        self.reg=Registry(self.k)
        self.performance=Performance(self.k)
        self.consolidate=Consolidation(self.k)
        self.cap=CapabilityBroker(self.k,b"k"*32)
        self.gateway=Gateway(self.k,local_services(),capabilities=self.cap)

    def manifest(self,*,read=None,write=None,services=None,providers=None,claim=True):
        return {"apiVersion":"filesys/v1","kind":"Agent","subject":"worker","crew":"analyze",
                "spec":{"read_prefixes":read if read is not None else ["/company/analyze"],
                        "write_prefixes":write if write is not None else ["/company/analyze"],
                        "services":services if services is not None else ["checksum","checksum-governed"],
                        "providers":providers if providers is not None else ["local-extractive"],"claim_tasks":claim}}

    def activate(self,manifest=None,version=0):
        proposed=self.reg.propose(self.admin,manifest or self.manifest(),expected_version=version)
        self.reg.activate(self.review,"worker",version=proposed["version"],manifest_hash=proposed["digest"])
        return proposed

    def put(self,path,body="source evidence",p=None,ttl=None):
        p=p or self.agent
        self.k.put(p,path,body,source="fixture",expected_version=0,ttl_seconds=ttl)
        self.k.promote(self.review,path,expected_version=1,reason="checked")
        row=self.k.read(p,path)
        return {"path":path,"version":row["version"],"digest":row["digest"],"quote":body}

    def trust(self,units=10):
        self.k.assess(self.review,self.agent.subject,METRICS)
        self.k.set_budget(self.admin,self.agent.subject,units)

    def task(self,tid="task"):
        self.k.submit(self.manager,tid,"analyze",{})
        return self.k.claim(self.agent)

    def review_task(self,i,*,governance=95,severity="none"):
        task=self.task(f"task{i}")
        self.now+=10**9
        self.k.complete(self.agent,task["task_id"],task["fence"],{"success":True})
        return self.performance.review(self.review,task["task_id"],quality=95,governance=governance,
                                       collaboration=95,target_seconds=5,severity=severity,evidence="verified result")

    def approval(self,payload,aid="approve"):
        self.k.request_approval(self.agent,aid,"checksum-governed",payload)
        self.k.decide_approval(self.review,aid,approve=True,reviewed_payload=payload)

    def ticket(self,payload,task,*,gid="grant",call="call",ttl=30):
        return self.cap.issue(self.review,gid,self.agent.subject,"checksum-governed",call,
                              task["task_id"],task["fence"],payload,ttl_seconds=ttl)["capability"]

    def test_strict_gate_rechecks_review_coverage(self):
        self.activate()
        self.reg.enforce(self.admin,reason="strict")
        self.k.set_budget(self.admin,self.agent.subject,10)
        for i in range(3):
            self.review_task(i)
        self.assertTrue(self.performance.refresh(self.review,"worker")["qualified"])
        self.gateway.invoke(self.agent,"initial","checksum",{})
        task=self.task("unreviewed")
        self.now+=10**9
        self.k.complete(self.agent,task["task_id"],task["fence"],{})
        with self.assertRaises(Denied):
            self.gateway.invoke(self.agent,"new","checksum",{})
        self.performance.review(self.review,task["task_id"],quality=95,governance=95,
                                collaboration=95,target_seconds=5,evidence="reviewed")
        self.gateway.invoke(self.agent,"after-review","checksum",{})

    def test_consolidation_respects_manifest_write_scope(self):
        ref=self.put("/company/analyze/source","exact source")
        self.activate(self.manifest(write=["/company/analyze/other"]))
        with self.assertRaises(Denied):
            self.consolidate.propose(self.agent,"p","/company/analyze/consolidated/out",
                                     expected_version=0,excerpts=[ref],title="summary")

    def test_manifest_independent_activation_and_exact_scope(self):
        allowed=self.put("/company/analyze/allowed/item","zebra approved")
        self.put("/company/analyze/allowed-extra/item","zebra hidden")
        proposed=self.reg.propose(self.admin,self.manifest(read=["/company/analyze/allowed"],write=["/company/analyze/allowed"]),expected_version=0)
        with self.assertRaises(Denied):
            self.k.read(self.agent,allowed["path"])
        with self.assertRaises(Denied):
            self.reg.activate(self.admin,"worker",version=1,manifest_hash=proposed["digest"])
        self.reg.activate(self.review,"worker",version=1,manifest_hash=proposed["digest"])
        self.assertEqual(self.k.read(self.agent,allowed["path"])["body"],"zebra approved")
        with self.assertRaises(Denied):
            self.k.read(self.agent,"/company/analyze/allowed-extra/item")
        self.assertEqual([x["path"] for x in self.k.hybrid_context(self.agent,"zebra")["evidence"]],[allowed["path"]])
        self.assertEqual([x["path"] for x in self.k.context(self.agent,"zebra")["evidence"]],[allowed["path"]])
        self.k.verify(self.admin)

    def test_manifest_scope_denies_provider_service_and_task(self):
        self.trust()
        self.activate(self.manifest(services=[],providers=[],claim=False))
        with self.assertRaises(Denied):
            self.gateway.invoke(self.agent,"call","checksum",{})
        with self.assertRaises(Denied):
            InferenceBroker(self.k).invoke(self.agent,"run","question")
        with self.assertRaises(Denied):
            self.k.claim(self.agent)
        with self.assertRaises(Denied):
            self.reg.propose(self.admin,self.manifest(write=["/personal/admin"]),expected_version=1)

    def test_strict_enforcement_resets_legacy_trust(self):
        self.trust()
        self.activate()
        self.reg.enforce(self.admin,reason="manifest rollout")
        self.assertEqual(self.k.trust(self.agent)["score"],0)
        with self.assertRaises(Denied):
            self.k.assess(self.review,self.agent.subject,METRICS)
        with self.assertRaises(Denied):
            self.k.claim(self.peer)
        with self.assertRaises(Denied):
            self.k.put(self.peer,"/company/analyze/hidden","data",source="test",expected_version=0)
        with self.assertRaises(Conflict):
            self.reg.enforce(self.admin,reason="repeat")
        self.assertEqual(self.k.context(self.other,"unknown")["evidence"],[])

    def test_manifest_revision_fail_closed(self):
        self.activate()
        proposed=self.reg.propose(self.admin,self.manifest(),expected_version=1)
        with self.assertRaises(Denied):
            self.k.claim(self.agent)
        with self.assertRaises(Conflict):
            self.reg.activate(self.review,"worker",version=2,manifest_hash="0"*64)
        self.reg.activate(self.review,"worker",version=2,manifest_hash=proposed["digest"])
        self.assertIsNone(self.k.claim(self.agent))

    def test_held_agent_cannot_execute_despite_manual_high_trust(self):
        self.trust()
        self.performance.hold(self.review,self.agent.subject,reason="critical incident")
        self.k.assess(self.admin,self.agent.subject,METRICS)
        with self.assertRaises(Denied):
            self.gateway.invoke(self.agent,"call","checksum",{})
        with self.assertRaises(Denied):
            self.k.claim(self.agent)
        self.assertEqual(self.performance.release(self.admin,self.agent.subject,reason="independent remediation")["state"],"released")
        self.assertEqual(self.k.trust(self.agent)["score"],0)

    def test_document_strategic_intake(self):
        self.assertEqual(strategic_intake(strategic_value=5,relevance=5,impact=5,confidence=100,effort=1,friction=1)["vsi"],100)
        self.assertEqual(strategic_intake(strategic_value=5,relevance=5,impact=5,confidence=100,effort=1,friction=1,governance_pass=False)["vsi"],0)
        with self.assertRaises(Invalid):
            strategic_intake(strategic_value=6,relevance=5,impact=5,confidence=100,effort=1,friction=1)

    def test_evidence_driven_trust_and_rollup(self):
        self.activate()
        self.reg.enforce(self.admin,reason="strict")
        for i in range(3):
            self.review_task(i)
        assessment=self.performance.refresh(self.review,self.agent.subject)
        self.assertTrue(assessment["qualified"])
        self.assertGreaterEqual(assessment["score"],92)
        self.assertEqual(assessment["terminal_tasks"],3)
        rollup=self.performance.rollup(self.manager)
        self.assertEqual(rollup["crews"]["analyze"]["qualified"],1)
        self.k.set_budget(self.admin,self.agent.subject,1)
        self.assertEqual(self.gateway.invoke(self.agent,"call","checksum",{})["state"],"complete")

    def test_unreviewed_terminal_task_blocks_qualification(self):
        for i in range(3):
            self.review_task(i)
        task=self.task("unreviewed")
        self.k.complete(self.agent,task["task_id"],task["fence"],{})
        assessed=self.performance.refresh(self.review,self.agent.subject)
        self.assertFalse(assessed["qualified"])
        self.assertEqual(assessed["score"],0)

    def test_critical_outcome_suspends_immediately(self):
        self.trust()
        result=self.review_task(1,severity="critical")
        self.assertTrue(result["circuit_breaker"])
        with self.assertRaises(Denied):
            self.k.claim(self.agent)
        with self.assertRaises(Denied):
            self.gateway.invoke(self.agent,"x","checksum",{})
        self.assertEqual(self.performance.refresh(self.review,self.agent.subject)["score"],0)

    def test_three_minor_outcomes_suspend(self):
        for i in range(3):
            outcome=self.review_task(i,severity="minor")
        self.assertTrue(outcome["circuit_breaker"])
        self.assertTrue(self.performance.rollup(self.manager)["held"])

    def test_duplicate_task_review_denied(self):
        self.review_task(1)
        with self.assertRaises(Conflict):
            self.performance.review(self.review,"task1",quality=95,governance=95,collaboration=95,target_seconds=1,evidence="duplicate")

    def test_consolidation_keeps_evidence_and_stales_on_revision(self):
        ref=self.put("/company/analyze/report","renewal approved")
        proposal=self.consolidate.propose(self.agent,"c1","/company/shared/consolidated/renewal",
                                           expected_version=0,excerpts=[ref],title="Renewal summary")
        result=self.consolidate.review(self.review,"c1",spec_hash=proposal["digest"],approve=True,reason="share approved")
        target=result["memory"]["path"]
        self.assertIn("renewal approved",self.k.read(self.peer,target)["body"])
        self.k.put(self.agent,ref["path"],"new renewal",source="update",expected_version=2)
        with self.assertRaises(Denied):
            self.k.read(self.peer,target)
        self.assertIn(target,[x["path"] for x in report(self.k,self.review)["stale"]])
        self.assertNotIn(target,[x["path"] for x in self.k.hybrid_context(self.peer,"renewal")["evidence"]])
        self.k.verify(self.admin)

    def test_consolidation_cannot_invent_quote_or_extend_ttl(self):
        ref=self.put("/company/analyze/report","renewal approved",ttl=10)
        with self.assertRaises(Invalid):
            self.consolidate.propose(self.agent,"bad","/company/analyze/consolidated/a",expected_version=0,
                                       excerpts=[ref|{"quote":"invented"}],title="bad")
        proposal=self.consolidate.propose(self.agent,"good","/company/analyze/consolidated/a",expected_version=0,excerpts=[ref],title="summary")
        self.consolidate.review(self.review,"good",spec_hash=proposal["digest"],approve=True,reason="checked")
        self.now+=10**9*10
        with self.assertRaises(Denied):
            self.k.read(self.agent,"/company/analyze/consolidated/a")

    def test_consolidation_review_checks_changed_evidence(self):
        ref=self.put("/company/analyze/report","renewal")
        proposal=self.consolidate.propose(self.agent,"c","/company/analyze/consolidated/a",expected_version=0,excerpts=[ref],title="summary")
        self.k.put(self.agent,ref["path"],"changed",source="edit",expected_version=2)
        with self.assertRaises(Conflict):
            self.consolidate.review(self.review,"c",spec_hash=proposal["digest"],approve=True,reason="checked")

    def test_capability_exact_request_binding_and_single_use(self):
        self.trust()
        task=self.task()
        payload={"value":1}
        self.approval(payload)
        token=self.ticket(payload,task)
        with self.assertRaises(Denied):
            self.gateway.invoke(self.agent,"wrong","checksum-governed",payload,approval_id="approve",task_id="task",fence=task["fence"],capability=token)
        result=self.gateway.invoke(self.agent,"call","checksum-governed",payload,approval_id="approve",task_id="task",fence=task["fence"],capability=token)
        self.assertEqual(result["state"],"complete")
        self.assertTrue(self.gateway.invoke(self.agent,"call","checksum-governed",payload)["replayed"])
        self.assertNotIn(token,json.dumps(self.k.events(self.admin)))
        self.k.verify(self.admin)

    def test_capability_tampered_and_revoked(self):
        self.trust()
        task=self.task()
        payload={}
        self.approval(payload)
        token=self.ticket(payload,task)
        with self.assertRaises(Denied):
            self.gateway.invoke(self.agent,"call","checksum-governed",payload,approval_id="approve",task_id="task",fence=task["fence"],capability=token+"x")
        self.cap.revoke(self.admin,"grant")
        with self.assertRaises(Denied):
            self.gateway.invoke(self.agent,"call","checksum-governed",payload,approval_id="approve",task_id="task",fence=task["fence"],capability=token)

    def test_capability_expiry_and_budget_rollback(self):
        self.trust(units=0)
        task=self.task()
        payload={}
        self.approval(payload)
        token=self.ticket(payload,task,ttl=1)
        with self.assertRaises(Denied):
            self.gateway.invoke(self.agent,"call","checksum-governed",payload,approval_id="approve",task_id="task",fence=task["fence"],capability=token)
        self.k.set_budget(self.admin,self.agent.subject,1)
        self.now+=10**9
        with self.assertRaises(Denied):
            self.gateway.invoke(self.agent,"call","checksum-governed",payload,approval_id="approve",task_id="task",fence=task["fence"],capability=token)
        new=self.ticket(payload,task,gid="new")
        self.assertEqual(self.gateway.invoke(self.agent,"call","checksum-governed",payload,approval_id="approve",task_id="task",fence=task["fence"],capability=new)["state"],"complete")

    def test_post_dispatch_hold_prevents_result_publication(self):
        self.trust()
        def handler(payload):
            self.performance.hold(self.review,self.agent.subject,reason="incident during operation")
            return {"ok":True}
        g=Gateway(self.k,[Service("local-test",frozenset({"analyze"}),1,2,handler)])
        with self.assertRaises(Conflict):
            g.invoke(self.agent,"call","local-test",{})
        with self.k.connection() as db:
            self.assertEqual(db.execute("SELECT state FROM calls").fetchone()[0],"indeterminate")

    def shared(self):
        path="/company/shared/direct"
        self.k.put(self.admin,path,"shared evidence",source="fixture",expected_version=0)
        self.k.promote(self.review,path,expected_version=1,reason="approved")
        return path

    def keys(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        key=Ed25519PrivateKey.generate()
        return key.private_bytes_raw(),key.public_key().public_bytes_raw()

    def test_federation_signature_recipient_quarantine_replay(self):
        path=self.shared()
        private,public=self.keys()
        fed=Federation(self.k)
        bundle=fed.export(self.admin,"bundle","beta",[path],purpose="approved share",ttl_seconds=60,private_key=private)
        target_admin=Principal("beta","admin","admin")
        target_review=Principal("beta","review","reviewer")
        with self.assertRaises(Denied):
            fed.import_bundle(self.admin,bundle,pinned_peers={"alpha":public})
        imported=fed.import_bundle(target_admin,bundle,pinned_peers={"alpha":public})
        dest=imported["records"][0]["path"]
        with self.assertRaises(Denied):
            self.k.read(self.other,dest)
        self.k.promote(target_review,dest,expected_version=1,reason="local review")
        self.assertEqual(self.k.read(self.other,dest)["body"],"shared evidence")
        with self.assertRaises(Conflict):
            fed.import_bundle(target_admin,bundle,pinned_peers={"alpha":public})
        self.k.verify(self.admin)
        self.k.verify(target_admin)

    def test_federation_no_private_export_tampered_and_expired(self):
        self.put("/company/analyze/private")
        path=self.shared()
        private,public=self.keys()
        fed=Federation(self.k)
        with self.assertRaises(Denied):
            fed.export(self.admin,"bad","beta",["/company/analyze/private"],purpose="no",ttl_seconds=1,private_key=private)
        bundle=fed.export(self.admin,"good","beta",[path],purpose="yes",ttl_seconds=1,private_key=private)
        target=Principal("beta","admin","admin")
        with self.assertRaises(IntegrityError):
            fed.import_bundle(target,bundle|{"payload":bundle["payload"]|{"purpose":"changed"}},pinned_peers={"alpha":public})
        self.now+=10**9
        with self.assertRaises(Denied):
            fed.import_bundle(target,bundle,pinned_peers={"alpha":public})

    def test_plan_claim_blocks_stale_evidence_after_commit(self):
        ref=self.put("/company/analyze/report","evidence")
        plan=Planner(self.k)
        proposal=plan.propose(self.manager,"p1",[{"id":"a","crew":"analyze","objective":"read","units":1,"value":1,"risk":"read","depends":[],"evidence":[ref["path"]]}],budget=1)
        plan.approve(self.review,"p1",spec_hash=proposal["spec_hash"])
        plan.commit(self.manager,"p1",spec_hash=proposal["spec_hash"])
        self.k.put(self.agent,ref["path"],"changed",source="edit",expected_version=2)
        self.assertIsNone(self.k.claim(self.agent))
        self.assertEqual(self.k.task_status(self.manager,"p1-a")["state"],"blocked")

if __name__=="__main__":
    unittest.main()
