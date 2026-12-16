"""Integration and adversarial regression tests for the third engineering increment."""
import base64
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.request import Request,urlopen
from urllib.error import HTTPError

from file_system import Kernel,Principal,Denied,Conflict,Invalid,IntegrityError
from file_system.vault import KeyRing,TenantKeys,Vault,b64,MAX_OBJECT
from file_system.inference import InferenceBroker,Provider,validate_result
from file_system.planner import Planner,select
from file_system.identity import TokenDirectory
from file_system.http_api import application
from file_system.recovery import backup

METRICS=dict.fromkeys(("quality","reliability","efficiency","governance","collaboration"),95)

class PhaseThree(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root=Path(self.folder.name)
        self.now=10**12
        self.k=Kernel(self.root/"state.db",clock=lambda:self.now)
        self.admin=Principal("alpha","admin","admin")
        self.review=Principal("alpha","review","reviewer","oversight")
        self.agent=Principal("alpha","agent","agent","analyze")
        self.peer=Principal("alpha","peer","agent","communicate")
        self.manager=Principal("alpha","manager","orchestrator","coordinate")
        self.other=Principal("beta","agent","agent","analyze")
        self.other_review=Principal("beta","review","reviewer")
        self.ring=KeyRing({"alpha":TenantKeys("v1",{"v1":b"a"*32}),"beta":TenantKeys("v1",{"v1":b"a"*32})})
        self.vault=Vault(self.k,self.ring)
        self.planner=Planner(self.k)
        self.broker=InferenceBroker(self.k)

    def put(self,name,body,p=None):
        p=p or self.agent
        path="/company/"+p.crew+"/"+name
        self.k.put(p,path,body,source="fixture",expected_version=0)
        self.k.promote(self.review if p.tenant=="alpha" else self.other_review,path,expected_version=1,reason="reviewed")
        return path

    def trust(self,units=20):
        self.k.assess(self.review,self.agent.subject,METRICS)
        self.k.set_budget(self.admin,self.agent.subject,units)

    def object(self,path="/company/analyze/report.bin",data=b"confidential bytes"):
        return self.vault.put(self.agent,path,b64(data),source="fixture",expected_version=0)

    def steps(self,path):
        return [{"id":"research","crew":"analyze","objective":"Review evidence","units":3,"value":8,"risk":"read","depends":[],"evidence":[path]},
                {"id":"review","crew":"analyze","objective":"Prepare evidence review","units":2,"value":10,"risk":"review","depends":["research"],"evidence":[path]},
                {"id":"expensive","crew":"analyze","objective":"Optional task","units":100,"value":1,"risk":"read","depends":[],"evidence":[]}]

    def test_artifact_quarantine_dedup_and_tenant_keys(self):
        result=self.object()
        self.assertEqual(result["state"],"quarantined")
        with self.assertRaises(Denied):
            self.vault.read(self.agent,result["path"])
        self.assertEqual(base64.b64decode(self.vault.read(self.review,result["path"],review=True)["content_b64"]),b"confidential bytes")
        self.vault.promote(self.review,result["path"],expected_version=1,reason="checked")
        self.assertEqual(self.vault.read(self.agent,result["path"])["content_b64"],b64(b"confidential bytes"))
        other=self.object("/company/analyze/second.bin")
        self.assertEqual(other["object_id"],result["object_id"])
        beta=self.vault.put(self.other,result["path"],b64(b"confidential bytes"),source="fixture")
        self.assertNotEqual(beta["object_id"],result["object_id"])
        self.assertEqual(self.vault.metrics(self.admin)["objects"],1)
        self.assertEqual(self.vault.metrics(self.admin)["reference_versions"],3)
        with self.assertRaises(Denied):
            self.vault.read(self.other,result["path"])
        self.k.verify(self.admin)

    def test_ciphertext_not_plaintext_and_tamper_detection(self):
        record=self.object(data=b"SENSITIVE-TEST-VALUE-unique")
        self.vault.promote(self.review,record["path"],expected_version=1,reason="checked")
        with self.k.connection() as db:
            row=db.execute("SELECT * FROM object_blobs").fetchone()
            self.assertNotIn("SENSITIVE-TEST-VALUE-unique",str(dict(row)))
            self.assertNotIn(b64(b"SENSITIVE-TEST-VALUE-unique"),row["ciphertext"])
            db.execute("UPDATE object_blobs SET ciphertext=?",(b64(b"x"*32),))
        with self.assertRaises(IntegrityError):
            self.vault.read(self.agent,record["path"])
        with self.assertRaises(IntegrityError):
            self.k.verify(self.admin)

    def test_key_rotation_read_old_and_new(self):
        first=self.object()
        self.vault.promote(self.review,first["path"],expected_version=1,reason="checked")
        ring=KeyRing({"alpha":TenantKeys("v2",{"v1":b"a"*32,"v2":b"b"*32})})
        v=Vault(self.k,ring)
        self.assertEqual(v.read(self.agent,first["path"])["key_id"],"v1")
        second=v.put(self.agent,"/company/analyze/new",b64(b"confidential bytes"),source="fixture")
        self.assertNotEqual(first["object_id"],second["object_id"])
        self.assertEqual(v.metrics(self.admin)["objects"],2)
        no_old=Vault(self.k,KeyRing({"alpha":TenantKeys("v2",{"v2":b"b"*32})}))
        with self.assertRaises(Denied):
            no_old.read(self.agent,first["path"])

    def test_vault_quota_and_version_race(self):
        v=Vault(self.k,self.ring,quota_bytes=MAX_OBJECT)
        result=v.put(self.agent,"/company/analyze/max",b64(b"x"*MAX_OBJECT),source="fixture")
        self.assertEqual(result["size_bytes"],MAX_OBJECT)
        with self.assertRaises(Denied):
            v.put(self.agent,"/company/analyze/new",b64(b"y"),source="fixture")
        def attempt(i):
            try:
                v.put(self.agent,"/company/analyze/race",b64(b"x"*MAX_OBJECT),source="fixture")
                return True
            except Conflict:
                return False
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(sum(pool.map(attempt,range(6))),1)
        self.assertEqual(v.metrics(self.admin)["objects"],1)

    def test_vault_invalid_and_expired(self):
        with self.assertRaises(Invalid):
            self.vault.put(self.agent,"/company/analyze/bad","!invalid",source="fixture")
        with self.assertRaises(Invalid):
            self.vault.put(self.agent,"/company/analyze/empty","",source="fixture")
        with self.assertRaises(Denied):
            self.vault.put(self.agent,"/customers/beta/file",b64(b"abc"),source="fixture")
        old=self.vault.put(self.agent,"/company/analyze/ttl",b64(b"abc"),source="fixture",ttl_seconds=1)
        self.now+=10**9
        with self.assertRaises(Conflict):
            self.vault.promote(self.review,old["path"],expected_version=1,reason="expired")

    def test_vault_backup_restore_with_external_key(self):
        record=self.object()
        self.vault.promote(self.review,record["path"],expected_version=1,reason="checked")
        copied=self.root/"backup.db"
        backup(self.root/"state.db",copied)
        restored=Vault(Kernel(copied),self.ring)
        self.assertEqual(restored.read(self.agent,record["path"])["content_b64"],b64(b"confidential bytes"))

    def test_key_config_private_permission(self):
        if os.name!="posix":
            self.skipTest("POSIX permission check")
        path=self.root/"keys.json"
        path.write_text(json.dumps({"alpha":{"active":"v1","keys":{"v1":b64(b"a"*32)}}}))
        path.chmod(0o644)
        with self.assertRaises(Invalid):
            KeyRing.load(path)
        path.chmod(0o600)
        self.assertEqual(KeyRing.load(path).active("alpha"),"v1")

    def test_inference_exact_citations_and_budget(self):
        path=self.put("report","The renewal contract expires in July.")
        self.trust(units=1)
        result=self.broker.invoke(self.agent,"run","renewal contract")
        self.assertEqual(result["result"]["status"],"supported")
        claim=result["result"]["claims"][0]
        self.assertEqual(claim["path"],path)
        body=self.k.read(self.agent,path)["body"]
        self.assertEqual(body[claim["start_char"]:claim["end_char"]],claim["quote"])
        self.assertTrue(self.broker.invoke(self.agent,"run","renewal contract")["replayed"])
        with self.assertRaises(Denied):
            self.broker.invoke(self.agent,"new","renewal contract")
        self.k.verify(self.admin)

    def test_inference_hallucinated_quote_rejected_and_no_retry(self):
        self.put("report","Contract renewal July.")
        self.trust()
        fake=Provider("fake",frozenset({"analyze"}),2,2,
                      lambda q,e:{"status":"supported","claims":[{"citation":e[0]["id"],"quote":"December"}]})
        b=InferenceBroker(self.k,[fake])
        with self.assertRaises(Conflict):
            b.invoke(self.agent,"run","contract",provider="fake")
        with self.assertRaises(Conflict):
            b.invoke(self.agent,"run","contract",provider="fake")
        with self.k.connection() as db:
            state=db.execute("SELECT state FROM model_runs WHERE run_id='run'").fetchone()["state"]
            self.assertEqual(state,"indeterminate")
            self.assertEqual(db.execute("SELECT remaining FROM budgets").fetchone()[0],18)

    def test_inference_external_provider_default_denied(self):
        self.trust()
        provider=Provider("remote",frozenset({"analyze"}),1,2,lambda q,e:self.fail("network provider called"),local=False)
        b=InferenceBroker(self.k,[provider])
        self.assertEqual(b.list(self.agent),[])
        with self.assertRaises(Denied):
            b.invoke(self.agent,"run","question",provider="remote")

    def test_inference_context_does_not_leak(self):
        self.put("note","zebra alpha")
        self.put("secret","zebra beta",p=self.other)
        self.put("secret","zebra communicate",p=self.peer)
        self.trust()
        output=self.broker.invoke(self.agent,"run","zebra")
        self.assertEqual([r["quote"] for r in output["result"]["claims"]],["zebra alpha"])

    def test_inference_stale_citation_prevents_replay(self):
        path=self.put("report","renewal data")
        self.trust()
        self.broker.invoke(self.agent,"run","renewal")
        self.k.put(self.agent,path,"new version",source="update",expected_version=2)
        with self.assertRaises(Conflict):
            self.broker.invoke(self.agent,"run","renewal")

    def test_inference_changed_during_dispatch_fails_closed(self):
        path=self.put("report","renewal data")
        self.trust()
        def mutate(question,evidence):
            self.k.put(self.agent,path,"new quarantine",source="update",expected_version=2)
            return {"status":"supported","claims":[{"citation":evidence[0]["id"],"quote":"renewal"}]}
        b=InferenceBroker(self.k,[Provider("mutator",frozenset({"analyze"}),1,2,mutate)])
        with self.assertRaises(Conflict):
            b.invoke(self.agent,"run","renewal",provider="mutator")

    def test_inference_schema_disallows_tool_call(self):
        with self.assertRaises(Invalid):
            validate_result({"status":"abstain","claims":[],"tool_calls":[{"name":"shell"}]},[])

    def test_plan_dependency_closure_and_atomic_commit(self):
        path=self.put("report","approved evidence")
        proposal=self.planner.propose(self.manager,"p1",self.steps(path),budget=5)
        self.assertEqual(proposal["spec"]["planned_units"],5)
        self.assertEqual(proposal["spec"]["omitted"],["expensive"])
        self.assertEqual([s["id"] for s in proposal["spec"]["steps"]],["research","review"])
        self.assertEqual(self.planner.get(self.review,"p1")["spec_hash"],proposal["spec_hash"])
        with self.assertRaises(Conflict):
            self.planner.commit(self.manager,"p1",spec_hash=proposal["spec_hash"])
        self.planner.approve(self.review,"p1",spec_hash=proposal["spec_hash"])
        commit=self.planner.commit(self.manager,"p1",spec_hash=proposal["spec_hash"])
        self.assertEqual(commit["tasks"],["p1-research","p1-review"])
        first=self.k.claim(self.agent)
        self.assertEqual(first["task_id"],"p1-research")
        self.assertIsNone(self.k.claim(self.agent))
        self.k.complete(self.agent,first["task_id"],first["fence"],{"done":True})
        self.assertEqual(self.k.claim(self.agent)["task_id"],"p1-review")
        self.k.verify(self.admin)

    def test_plan_rejects_stale_evidence_and_cross_crew(self):
        path=self.put("report","approved evidence")
        steps=self.steps(path)
        steps[0]["crew"]="communicate"
        with self.assertRaises(Denied):
            self.planner.propose(self.manager,"p1",steps,budget=5)
        proposal=self.planner.propose(self.manager,"p2",self.steps(path),budget=5)
        self.planner.approve(self.review,"p2",spec_hash=proposal["spec_hash"])
        self.k.put(self.agent,path,"changed",source="update",expected_version=2)
        with self.assertRaises(Conflict):
            self.planner.commit(self.manager,"p2",spec_hash=proposal["spec_hash"])
        self.assertIsNone(self.k.claim(self.agent))

    def test_plan_task_collision_rolls_back_all(self):
        path=self.put("report","approved evidence")
        proposal=self.planner.propose(self.manager,"p1",self.steps(path),budget=5)
        self.planner.approve(self.review,"p1",spec_hash=proposal["spec_hash"])
        self.k.submit(self.manager,"p1-review","analyze",{})
        with self.assertRaises(Conflict):
            self.planner.commit(self.manager,"p1",spec_hash=proposal["spec_hash"])
        with self.assertRaises(Denied):
            self.k.task_status(self.manager,"p1-research")
        self.assertEqual(self.planner.get(self.manager,"p1")["state"],"approved")

    def test_plan_self_approval_and_digest_mismatch(self):
        path=self.put("report","approved evidence")
        proposal=self.planner.propose(self.admin,"p1",self.steps(path),budget=5)
        with self.assertRaises(Denied):
            self.planner.approve(self.admin,"p1",spec_hash=proposal["spec_hash"])
        with self.assertRaises(Conflict):
            self.planner.approve(self.review,"p1",spec_hash="0"*64)

    def test_exact_evidence_gate_rejects_similar_false_positives(self):
        from file_system.evaluation import Case,evaluate,qualify
        expected=self.put("record-1","project codeword1 acquisition")
        for i in range(2,12):
            self.put(f"record-{i}",f"project codeword{i} acquisition")
        cases=[Case("codeword1",(expected,))]
        baseline=evaluate(self.k,self.agent,cases,mode="lexical")
        candidate=evaluate(self.k,self.agent,cases,mode="hybrid")
        self.assertEqual(candidate["metrics"]["precision"],1.0)
        self.assertTrue(qualify(baseline,candidate)["accepted"])

    def test_reference_console_http_and_new_endpoints(self):
        token="a"*48
        ids=TokenDirectory({hashlib.sha256(token.encode()).hexdigest():
                            dict(tenant="alpha",subject="admin",role="admin",crew="operate")})
        server=ThreadingHTTPServer(("127.0.0.1",0),application(self.k,ids,vault=self.vault))
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join,3)
        self.addCleanup(server.shutdown)
        base=f"http://127.0.0.1:{server.server_port}"
        with urlopen(base+"/console",timeout=3) as response:
            self.assertIn(b"Intelligence operations",response.read())
            self.assertIn("frame-ancestors 'none'",response.headers["Content-Security-Policy"])
        with urlopen(base+"/console/app.js",timeout=3) as response:
            self.assertNotIn(b"localStorage",response.read())
        def post(path,body,authenticated=True):
            headers={"Content-Type":"application/json"}
            if authenticated:
                headers["Authorization"]="Bearer "+token
            req=Request(base+path,data=json.dumps(body).encode(),headers=headers)
            with urlopen(req,timeout=3) as response:
                return json.load(response)["data"]
        with self.assertRaises(HTTPError) as e:
            post("/v1/ops/summary",{},False)
        self.assertEqual(e.exception.code,401)
        self.assertEqual(post("/v1/ops/summary",{})["tenant"],"alpha")
        self.assertEqual(post("/v1/artifacts/metrics",{})["objects"],0)
        self.assertEqual(post("/v1/inference/providers",{})[0]["id"],"local-extractive")

if __name__=="__main__":
    unittest.main()
