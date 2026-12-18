"""Adversarial checks for replay, approval, intelligence and offline recovery."""
from pathlib import Path
import concurrent.futures
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from file_system import Kernel,Principal,Denied,Conflict,Invalid,IntegrityError
from file_system.gateway import Gateway,Service,local_services
from file_system.knowledge import fact_record
from file_system.evaluation import Case,evaluate,qualify,record_qualification
from file_system.recovery import backup,validate_database
from file_system.worker_exec import execute
from file_system.witness import sign,verify_prefix,verify_signature

METRICS=dict.fromkeys(("quality","reliability","efficiency","governance","collaboration"),95)

class AdvancedTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root=Path(self.folder.name)
        self.now=10**12
        self.k=Kernel(self.root/"state.db",clock=lambda:self.now)
        self.admin=Principal("acme","admin","admin")
        self.agent=Principal("acme","agent","agent","analyze")
        self.review=Principal("acme","review","reviewer","oversight")
        self.manager=Principal("acme","manager","orchestrator","coordinate")
        self.peer=Principal("acme","peer","agent","analyze")
        self.other=Principal("other","agent","agent","analyze")

    def put(self,name,body,p=None):
        p=p or self.agent
        path="/company/"+p.crew+"/"+name
        self.k.put(p,path,body,source="fixture:"+name,expected_version=0)
        reviewer=self.review if p.tenant=="acme" else Principal(p.tenant,"review","reviewer")
        self.k.promote(reviewer,path,expected_version=1,reason="fixture verified")
        return path

    def ready(self,units=10):
        self.k.assess(self.review,"agent",METRICS)
        self.k.set_budget(self.admin,"agent",units)
        return Gateway(self.k,local_services())

    def task(self,tid="first"):
        self.k.submit(self.manager,tid,"analyze",{"task":"test"})
        return self.k.claim(self.agent,lease_seconds=5)

    def grant(self,payload,aid="grant",service="extract-terms",ttl=60):
        self.k.request_approval(self.agent,aid,service,payload,ttl_seconds=ttl)
        self.k.decide_approval(self.review,aid,approve=True,reviewed_payload=payload)
        return aid

    def test_full_projection_replay(self):
        self.ready()
        first=self.k.snapshot(self.admin)
        self.put("paper","new knowledge")
        task=self.task()
        self.k.complete(self.agent,"first",task["fence"],{"done":True})
        second=self.k.snapshot(self.admin)
        self.assertEqual(second["tables"]["memory"]["rows"],2)
        self.assertEqual(second["tables"]["tasks"]["rows"],1)
        self.assertNotEqual(first["digest"],second["digest"])
        self.assertEqual(self.k.snapshot(self.admin,through=first["through"]),first)
        self.assertEqual(Kernel(self.root/"state.db").snapshot(self.admin),second)
        self.k.verify(self.admin)

    def test_projection_mutation_bypass_detected(self):
        self.ready()
        with self.k.connection() as db:
            db.execute("UPDATE budgets SET remaining=1000 WHERE tenant='acme'")
        with self.assertRaises(IntegrityError):
            self.k.verify(self.admin)
        with self.assertRaises(IntegrityError):
            self.k.set_budget(self.admin,"agent",20)

    def test_projection_journal_append_only(self):
        self.ready()
        with self.k.connection() as db:
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute("DELETE FROM projection_journal")
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute("UPDATE projection_journal SET ordinal=99")

    def test_projection_tamper_after_trigger_drop(self):
        self.ready()
        with self.k.connection() as db:
            db.execute("DROP TRIGGER projection_no_update")
            db.execute("UPDATE projection_journal SET after_json='{}' WHERE table_name='budgets'")
        with self.assertRaises(IntegrityError):
            self.k.verify(self.admin)

    def test_unjournaled_write_rollback(self):
        self.ready()
        old=self.k.snapshot(self.admin)
        with self.assertRaises(IntegrityError):
            with self.k.transaction() as db:
                db.execute("UPDATE budgets SET remaining=999")
        self.assertEqual(self.k.snapshot(self.admin),old)

    def test_snapshot_denied_and_tenant_separated(self):
        self.put("one","acme memory")
        self.put("two","other memory",p=self.other)
        self.assertEqual(self.k.snapshot(self.admin)["tables"]["memory"]["rows"],2)
        with self.assertRaises(Denied):
            self.k.snapshot(self.agent)
        self.assertEqual(self.k.snapshot(Principal("other","admin","admin"))["tables"]["memory"]["rows"],2)

    def test_snapshot_rejects_mid_transaction_cursor(self):
        self.ready()
        with self.assertRaises(Invalid):
            self.k.snapshot(self.admin,through=1)

    def test_approval_exact_request_and_single_use(self):
        gateway=self.ready()
        task=self.task()
        payload={"text":"private enterprise analysis"}
        aid=self.grant(payload)
        with self.assertRaises(Denied):
            gateway.invoke(self.agent,"a","extract-terms",{"text":"changed"},approval_id=aid,task_id="first",fence=task["fence"])
        result=gateway.invoke(self.agent,"a","extract-terms",payload,approval_id=aid,task_id="first",fence=task["fence"])
        self.assertIn("enterprise",result["result"]["terms"])
        self.assertTrue(gateway.invoke(self.agent,"a","extract-terms",payload)["replayed"])
        with self.assertRaises(Denied):
            gateway.invoke(self.agent,"b","extract-terms",payload,approval_id=aid,task_id="first",fence=task["fence"])

    def test_approval_payload_must_be_independently_reviewed(self):
        payload={"text":"expected"}
        self.k.request_approval(self.agent,"grant","extract-terms",payload)
        with self.assertRaises(Denied):
            self.k.decide_approval(self.review,"grant",approve=True,reviewed_payload={"text":"different"})
        with self.assertRaises(Denied):
            self.k.decide_approval(self.agent,"grant",approve=True,reviewed_payload=payload)
        self.assertEqual(self.k.decide_approval(self.review,"grant",approve=False)["state"],"rejected")

    def test_approval_expiration(self):
        gateway=self.ready()
        task=self.task()
        payload={"text":"expired"}
        aid=self.grant(payload,ttl=1)
        self.now+=10**9
        with self.assertRaises(Denied):
            gateway.invoke(self.agent,"a","extract-terms",payload,approval_id=aid,task_id="first",fence=task["fence"])

    def test_approval_rollback_if_budget_insufficient(self):
        gateway=self.ready(units=0)
        task=self.task()
        payload={"text":"approved"}
        aid=self.grant(payload)
        with self.assertRaises(Denied):
            gateway.invoke(self.agent,"a","extract-terms",payload,approval_id=aid,task_id="first",fence=task["fence"])
        self.k.set_budget(self.admin,"agent",2)
        result=gateway.invoke(self.agent,"a","extract-terms",payload,approval_id=aid,task_id="first",fence=task["fence"])
        self.assertEqual(result["state"],"complete")

    def test_approval_concurrent_consumption(self):
        gateway=self.ready()
        task=self.task()
        payload={"text":"one grant"}
        aid=self.grant(payload)
        def call(i):
            try:
                gateway.invoke(self.agent,"op"+str(i),"extract-terms",payload,approval_id=aid,task_id="first",fence=task["fence"])
                return 1
            except Denied:
                return 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(call,range(12))),1)

    def test_approval_not_valid_for_other_agent(self):
        self.ready()
        payload={"text":"bound"}
        aid=self.grant(payload)
        self.k.assess(self.review,"peer",METRICS)
        self.k.set_budget(self.admin,"peer",10)
        gateway=Gateway(self.k,[Service("extract-terms",frozenset({"analyze"}),1,2,lambda x:x,approval_required=True)])
        with self.assertRaises(Denied):
            gateway.invoke(self.peer,"call","extract-terms",payload,approval_id=aid)

    def test_task_renewal_fencing_and_cancellation(self):
        task=self.task()
        self.now+=4*10**9
        renewed=self.k.renew(self.agent,"first",task["fence"],lease_seconds=10)
        self.assertGreater(renewed["lease_ns"],task["lease_ns"])
        with self.assertRaises(Denied):
            self.k.renew(self.peer,"first",task["fence"])
        self.k.cancel(self.manager,"first",reason="stop")
        with self.assertRaises(Conflict):
            self.k.complete(self.agent,"first",task["fence"],{})
        self.k.submit(self.manager,"child","analyze",{},["first"])
        self.assertIsNone(self.k.claim(self.peer))
        self.assertEqual(self.k.task_status(self.manager,"child")["state"],"blocked")

    def test_task_bound_gateway_rejects_stale_worker(self):
        gateway=self.ready()
        task=self.task()
        payload={"text":"stale"}
        aid=self.grant(payload)
        self.now+=5*10**9
        with self.assertRaises(Conflict):
            gateway.invoke(self.agent,"call","extract-terms",payload,approval_id=aid,task_id="first",fence=task["fence"])
        self.assertIsNotNone(self.k.claim(self.peer))

    def test_hybrid_spelling_and_exact_citation(self):
        path=self.put("report","The organization models renewable electricity procurement.")
        self.put("food","banana bread recipe")
        result=self.k.hybrid_context(self.agent,"renewble electricity",max_chars=30)
        self.assertEqual(result["evidence"][0]["path"],path)
        row=result["evidence"][0]
        stored=self.k.read(self.agent,path)
        self.assertEqual(stored["body"][row["start_char"]:row["end_char"]],row["excerpt"])
        self.assertLessEqual(result["used_chars"],30)

    def test_hybrid_quarantine_and_cross_tenant_no_leak(self):
        self.put("public","zebra intelligence")
        self.put("secret","zebra confidential",p=self.other)
        self.k.put(self.agent,"/company/analyze/draft","zebra unreleased",source="draft",expected_version=0)
        result=self.k.hybrid_context(self.agent,"zebra")
        self.assertEqual([row["path"] for row in result["evidence"]],["/company/analyze/public"])

    def test_graph_cycle_conflict_and_typed_edges(self):
        self.put("f1",fact_record("A","owns",{"entity_ref":"B"}))
        self.put("f2",fact_record("B","manages",{"entity_ref":"A"}))
        self.put("f3",fact_record("A","location","New York"))
        self.put("f4",fact_record("A","location","London"))
        self.put("f5",fact_record("A","note","C"))
        self.put("f6",fact_record("C","hidden","not an explicit edge"))
        result=self.k.explore_graph(self.agent,"A",max_depth=5)
        self.assertEqual(result["visited"],["A","B"])
        self.assertEqual(len(result["edges"]),3)
        self.assertEqual(result["conflicts"][0]["predicate"],"location")

    def test_graph_bounded_and_tenant_isolated(self):
        self.put("f1",fact_record("A","owns",{"entity_ref":"B"}))
        self.put("f2",fact_record("A","secret","other"),p=self.other)
        result=self.k.explore_graph(self.agent,"A",max_edges=1)
        self.assertEqual(len(result["edges"]),1)
        self.assertEqual(result["edges"][0]["predicate"],"owns")

    def test_offline_eval_qualification(self):
        expected=self.put("renewal","renewal contract")
        self.put("other","banana recipe")
        cases=[Case("renewal",(expected,)),Case("zzzzzz",())]
        base=evaluate(self.k,self.agent,cases,mode="lexical")
        candidate=evaluate(self.k,self.agent,cases)
        decision=record_qualification(self.k,self.review,base,candidate)
        self.assertTrue(decision["accepted"])
        self.assertIn("evaluation.qualification",[e["kind"] for e in self.k.events(self.admin)])
        self.k.snapshot(self.admin)  # event-only evaluations do not break snapshot default
        malicious=evaluate(self.k,self.agent,[Case("renewal",(),(expected,))])
        with self.assertRaises(Invalid):
            qualify(base,malicious)

    def test_evaluation_rejects_forbidden_evidence(self):
        path=self.put("report","renewal")
        cases=[Case("renewal",(),(path,))]
        base=evaluate(self.k,self.agent,cases,mode="lexical")
        candidate=evaluate(self.k,self.agent,cases)
        self.assertIn("forbidden evidence",qualify(base,candidate)["violations"])

    def test_backup_restore_and_no_overwrite(self):
        self.ready()
        self.put("memory","recover this")
        original=self.k.snapshot(self.admin)
        copied=self.root/"backup.db"
        result=backup(self.root/"state.db",copied)
        self.assertEqual(result["tenants"],1)
        restored=Kernel(copied)
        self.assertEqual(restored.snapshot(self.admin),original)
        self.assertEqual(validate_database(copied),result["heads"])
        with self.assertRaises(Invalid):
            backup(self.root/"state.db",copied)

    def test_backup_rejects_corrupt_projection(self):
        self.ready()
        with self.k.connection() as db:
            db.execute("UPDATE budgets SET remaining=999")
        target=self.root/"bad.db"
        with self.assertRaises(IntegrityError):
            backup(self.root/"state.db",target)
        self.assertFalse(target.exists())

    @unittest.skipUnless(shutil.which("openssl"),"OpenSSL needed")
    def test_independent_signed_checkpoint(self):
        self.ready()
        key=self.root/"key.pem"
        pub=self.root/"pub.pem"
        subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",str(key)],check=True,capture_output=True)
        subprocess.run(["openssl","pkey","-in",str(key),"-pubout","-out",str(pub)],check=True,capture_output=True)
        witness=sign(self.k,self.admin,private_key=key,public_key=pub)
        self.put("new","later")
        self.assertGreater(verify_prefix(self.k,self.admin,witness,public_key=pub)["seq"],witness["seq"])
        with self.assertRaises(IntegrityError):
            verify_signature(witness|{"digest":"0"*64},pub)

    def test_aggregate_control_plane(self):
        self.ready()
        self.put("one","acme private")
        self.put("two","other private",p=self.other)
        result=self.k.operations(self.manager)
        self.assertEqual(result["current_memory"],{"trusted":1})
        self.assertEqual(result["budget_remaining"],10)
        self.assertNotIn("private",str(result))
        with self.assertRaises(Denied):
            self.k.operations(self.agent)

    def test_counterfactual_scheduler_is_pure_and_constrained(self):
        from file_system.simulation import Job,compare
        jobs=[Job("a","analyze",5,5,1),Job("b","analyze",2,3,10),
              Job("c","operate",1,1,4,("b",),deadline=4)]
        results=compare(jobs,{"analyze":1,"operate":1},4)
        for run in results["runs"]:
            self.assertLessEqual(run["spent"],4)
            self.assertEqual(run["completed"],2)
            start={e["job"]:e["time"] for e in run["trace"] if e["event"]=="start"}
            finish={e["job"]:e["time"] for e in run["trace"] if e["event"]=="finish"}
            self.assertGreaterEqual(start["c"],finish["b"])
        self.assertEqual(self.k.verify(self.admin)["seq"],0)

    def test_fixed_subprocess_capabilities(self):
        self.assertEqual(execute("word-count",{"text":"one two"}),{"words":2})
        with self.assertRaises(Invalid):
            execute("shell",{"command":"echo blocked"})
        with self.assertRaises(Conflict):
            execute("word-count",{"not_text":"invalid"})

if __name__=="__main__":
    unittest.main()
