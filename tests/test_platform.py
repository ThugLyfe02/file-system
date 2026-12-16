import concurrent.futures
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from http.server import ThreadingHTTPServer
from file_system import Kernel, Principal, Denied, Conflict, Invalid, IntegrityError
from file_system.gateway import Gateway, Service, local_services
from file_system.identity import TokenDirectory
from file_system.http_api import application
from file_system.policy import canonical_path, trust_score

METRICS = dict.fromkeys(("quality","reliability","efficiency","governance","collaboration"), 92)

class PlatformTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name)/"state.db"
        self.now = 10**12
        self.k = Kernel(self.path, clock=lambda: self.now)
        self.admin = Principal("alpha", "alice", "admin")
        self.reviewer = Principal("alpha", "review", "reviewer", "oversight")
        self.agent = Principal("alpha", "agent1", "agent", "analyze")
        self.peer = Principal("alpha", "agent2", "agent", "analyze")
        self.other = Principal("beta", "agent1", "agent", "analyze")
        self.manager = Principal("alpha", "manager", "orchestrator", "coordinate")
        self.memory = "/company/analyze/report"

    def write(self, path=None, version=0, body="renewal analysis", **kwargs):
        return self.k.put(self.agent, path or self.memory, body, source="ticket:1",
                          expected_version=version, **kwargs)

    def approve(self, path=None, version=1):
        return self.k.promote(self.reviewer, path or self.memory, expected_version=version, reason="checked")

    def ready(self, units=5):
        self.k.assess(self.reviewer, self.agent.subject, METRICS)
        self.k.set_budget(self.admin, self.agent.subject, units)
        return Gateway(self.k, local_services())

    def test_path_normalization_rejects_ambiguous_paths(self):
        for path in ["/company/a/../b","/company//b","/company/%2e%2e","company/a","/company/a\\b","/company/a\n"]:
            with self.subTest(path=path), self.assertRaises(Invalid):
                canonical_path(path)

    def test_quarantine_and_review(self):
        self.assertEqual(self.write()["state"], "quarantined")
        with self.assertRaises(Denied):
            self.k.read(self.agent, self.memory)
        self.assertEqual(self.k.read(self.reviewer, self.memory, review=True)["version"], 1)
        self.approve()
        self.assertEqual(self.k.read(self.agent, self.memory)["body"], "renewal analysis")
        with self.assertRaises(Denied):
            self.k.read(self.agent, self.memory, version=1)

    def test_tenant_and_crew_isolation(self):
        self.write()
        self.approve()
        with self.assertRaises(Denied):
            self.k.read(self.other, self.memory)
        with self.assertRaises(Denied):
            self.k.read(Principal("alpha","writer","agent","communicate"), self.memory)
        with self.assertRaises(Denied):
            self.write("/customers/beta/report")

    def test_privileged_zones(self):
        for path in ["/platform/rules","/personal/alice/data","/team/alice/data","/audit/log","/company/shared/report"]:
            with self.subTest(path=path), self.assertRaises(Denied):
                self.write(path)
        self.k.put(self.admin, "/platform/rules", "policy", source="admin", expected_version=0)
        self.assertEqual(self.k.read(self.agent, "/platform/rules")["body"], "policy")

    def test_independent_review(self):
        self.k.put(self.reviewer, self.memory, "draft", source="test", expected_version=0)
        with self.assertRaises(Denied):
            self.approve()

    def test_optimistic_concurrency(self):
        def attempt(i):
            try:
                self.write(body=f"report {i}")
                return True
            except Conflict:
                return False
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(attempt, range(24))), 1)
        self.assertEqual(self.k.verify(self.admin)["seq"], 1)

    def test_expiry_and_latest_quarantine(self):
        self.write(ttl_seconds=1)
        self.approve()
        self.now += 10**9
        with self.assertRaises(Denied):
            self.k.read(self.agent, self.memory)
        self.write(version=2)
        self.assertEqual(self.k.context(self.agent, "renewal")["evidence"], [])

    def test_retrieval_provenance_and_budget(self):
        self.write(body="renewal data with supporting evidence")
        self.approve()
        ctx = self.k.context(self.agent, "renewal", max_chars=7)
        self.assertEqual(ctx["used_chars"], 7)
        self.assertTrue(ctx["evidence"][0]["truncated"])
        self.assertEqual(ctx["evidence"][0]["source"], "ticket:1")
        self.assertEqual(self.k.context(self.other, "renewal")["evidence"], [])

    def test_audit_append_only(self):
        self.write()
        with self.k.connection() as db:
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute("DELETE FROM events")
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute("UPDATE events SET actor='x'")

    def test_checkpoint_and_restart(self):
        self.write()
        key = b"x"*32
        checkpoint = self.k.checkpoint(self.admin, key)
        self.approve()
        restarted = Kernel(self.path, clock=lambda: self.now)
        self.assertGreater(restarted.verify(self.admin, checkpoint=checkpoint, key=key)["seq"], checkpoint["seq"])
        with self.assertRaises(IntegrityError):
            restarted.verify(self.admin, checkpoint=checkpoint, key=b"y"*32)

    def test_memory_tamper_detected(self):
        self.write()
        self.approve()
        with self.k.connection() as db:
            db.execute("UPDATE memory SET body='forged' WHERE version=2")
        with self.assertRaises(IntegrityError):
            self.k.read(self.agent, self.memory)
        with self.assertRaises(IntegrityError):
            self.k.verify(self.admin)

    def test_memory_deleted_detected(self):
        self.write()
        with self.k.connection() as db:
            db.execute("DELETE FROM memory")
        with self.assertRaises(IntegrityError):
            self.k.verify(self.admin)

    def test_trust_circuit_breaker(self):
        self.assertEqual(trust_score(METRICS), (92,5))
        self.assertEqual(trust_score(METRICS | {"governance": 69}), (0,1))
        self.assertEqual(trust_score(METRICS, True), (0,1))
        with self.assertRaises(Denied):
            self.k.assess(self.agent, self.agent.subject, METRICS)

    def test_budget_and_idempotency(self):
        gateway = self.ready(units=1)
        result = gateway.invoke(self.agent, "op1", "checksum", {"x":1})
        self.assertFalse(result["replayed"])
        self.assertTrue(gateway.invoke(self.agent, "op1", "checksum", {"x":1})["replayed"])
        with self.assertRaises(Conflict):
            gateway.invoke(self.agent, "op1", "checksum", {"x":2})
        with self.assertRaises(Denied):
            gateway.invoke(self.agent, "op2", "checksum", {"x":1})

    def test_concurrent_reservation_no_overspend(self):
        gateway = self.ready(units=3)
        def invoke(i):
            try:
                gateway.invoke(self.agent, f"op{i}", "checksum", i)
                return True
            except Denied:
                return False
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(invoke, range(20))), 3)

    def test_duplicate_dispatch_only_once(self):
        self.ready()
        gate = threading.Event()
        entered = threading.Event()
        def handler(payload):
            entered.set()
            if not gate.wait(4):
                raise RuntimeError("test timeout")
            return payload
        gateway = Gateway(self.k, [Service("test", frozenset({"analyze"}),1,2,handler)])
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            future = pool.submit(gateway.invoke, self.agent, "same", "test", 1)
            try:
                self.assertTrue(entered.wait(4))
                with self.assertRaises(Conflict):
                    gateway.invoke(self.agent, "same", "test", 1)
            finally:
                gate.set()
            self.assertEqual(future.result()["result"], 1)

    def test_gateway_never_overrides_allowlist(self):
        gateway = self.ready()
        with self.assertRaises(Denied):
            gateway.invoke(self.agent, "op1", "unregistered", {})
        self.k.assess(self.reviewer, self.agent.subject, METRICS, critical=True)
        with self.assertRaises(Denied):
            gateway.invoke(self.agent, "op2", "checksum", {})

    def test_indeterminate_dispatch(self):
        self.ready()
        def broken(_):
            raise RuntimeError("uncertain")
        gateway = Gateway(self.k, [Service("test",frozenset({"analyze"}),1,2,broken)])
        with self.assertRaises(Conflict):
            gateway.invoke(self.agent, "op", "test", {})
        with self.assertRaises(Conflict):
            gateway.invoke(self.agent, "op", "test", {})
        self.assertEqual(gateway.reconcile(self.reviewer,"op", evidence="manual check", outcome="abandoned")["state"],"reconciled_abandoned")

    def test_dag_and_lease_fencing(self):
        self.k.submit(self.manager,"first","analyze",{})
        self.k.submit(self.manager,"second","analyze",{},["first"])
        claim = self.k.claim(self.agent, lease_seconds=1)
        self.assertEqual(claim["task_id"],"first")
        self.assertIsNone(self.k.claim(self.peer))
        self.now += 10**9
        retry = self.k.claim(self.agent)
        self.assertGreater(retry["fence"],claim["fence"])
        with self.assertRaises(Conflict):
            self.k.complete(self.agent,"first",claim["fence"],{})
        self.k.complete(self.agent,"first",retry["fence"],{})
        self.assertEqual(self.k.claim(self.peer)["task_id"],"second")

    def test_failed_dependency_blocks_downstream(self):
        self.k.submit(self.manager,"first","analyze",{})
        self.k.submit(self.manager,"second","analyze",{},["first"])
        claim = self.k.claim(self.agent)
        self.k.complete(self.agent,"first",claim["fence"],{},failed=True)
        self.assertIsNone(self.k.claim(self.peer))
        self.assertIn("task.blocked",[event["kind"] for event in self.k.events(self.admin)])

    def test_task_retry_limit(self):
        self.k.submit(self.manager,"first","analyze",{})
        for _ in range(3):
            self.assertIsNotNone(self.k.claim(self.agent, lease_seconds=1))
            self.now += 10**9
        self.assertIsNone(self.k.claim(self.agent))

    def test_temporal_fact_conflict_and_abstention(self):
        from file_system.knowledge import fact_record
        self.write(body=fact_record("contract", "renewal", "June", valid_from_ns=0))
        self.approve()
        before = self.now
        self.now += 1
        path = "/company/analyze/second"
        self.write(path, body=fact_record("contract", "renewal", "July"))
        self.approve(path)
        result = self.k.resolve_fact(self.agent, "contract", "renewal")
        self.assertEqual(result["status"], "conflicted")
        self.assertIsNone(result["value"])
        self.assertEqual(len(result["alternatives"]), 2)
        self.assertEqual(self.k.resolve_fact(self.agent, "contract", "renewal", known_at_ns=before)["value"], "June")
        self.assertEqual(self.k.resolve_fact(self.other, "contract", "renewal")["status"], "unknown")

    def test_temporal_fact_valid_time(self):
        from file_system.knowledge import fact_record
        self.write(body=fact_record("contract", "renewal", "June", valid_from_ns=20, valid_until_ns=50))
        self.approve()
        self.assertEqual(self.k.resolve_fact(self.agent,"contract","renewal",valid_at_ns=19)["status"],"unknown")
        self.assertEqual(self.k.resolve_fact(self.agent,"contract","renewal",valid_at_ns=20)["value"],"June")
        self.assertEqual(self.k.resolve_fact(self.agent,"contract","renewal",valid_at_ns=50)["status"],"unknown")

    def test_task_status_isolated(self):
        self.k.submit(self.manager,"first","analyze",{})
        with self.assertRaises(Denied):
            self.k.task_status(self.other,"first")
        with self.assertRaises(Denied):
            self.k.task_status(self.agent,"first")
        claim = self.k.claim(self.agent)
        self.k.complete(self.agent,"first",claim["fence"],{"ok":True})
        self.assertEqual(self.k.task_status(self.agent,"first")["result"],{"ok":True})

    def test_http_identity_and_tenant_binding(self):
        token = "a"*48
        identities = TokenDirectory({hashlib.sha256(token.encode()).hexdigest(): dict(tenant="alpha",subject="agent1",role="agent",crew="analyze")})
        server = ThreadingHTTPServer(("127.0.0.1", 0), application(self.k, identities))
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join, 3)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"
        def post(path, data, auth=token):
            req = Request(base+path, data=json.dumps(data).encode(),
                          headers={"Content-Type":"application/json","Authorization":"Bearer "+auth})
            with urlopen(req, timeout=3) as response:
                return json.load(response)
        with self.assertRaises(HTTPError) as e:
            post("/v1/budget/set",{"subject":"agent1","units":100})
        self.assertEqual(e.exception.code,403)
        with self.assertRaises(HTTPError) as e:
            post("/v1/context",{"query":"renewal","p":{"role":"admin"}})
        self.assertEqual(e.exception.code,400)
        with self.assertRaises(HTTPError) as e:
            post("/v1/context",{"query":"renewal"},auth="z"*48)
        self.assertEqual(e.exception.code,401)
        self.assertEqual(post("/v1/context",{"query":"renewal"})["data"]["evidence"],[])

if __name__ == "__main__":
    unittest.main()
