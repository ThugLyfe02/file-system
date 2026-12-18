"""Transactional application kernel; all state mutations and audit events share a commit."""
from contextlib import contextmanager
from pathlib import Path
import hashlib
import hmac
import json
import math
import sqlite3
import time
from .policy import (Principal, Denied, Conflict, Invalid, IntegrityError,
                     identifier, canonical_path, authorize, require, trust_score, CREWS)

ZERO = "0" * 64
MAX_BODY = 100_000

def canonical(value):
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    except (ValueError, TypeError) as exc:
        raise Invalid("not canonical JSON") from exc

def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()

def bounded_text(value, limit=MAX_BODY):
    if not isinstance(value, str) or not value.strip() or len(value.encode()) > limit:
        raise Invalid("invalid or oversized text")
    return value

def integer(value, lo, hi):
    if type(value) is not int or not lo <= value <= hi:
        raise Invalid("integer outside allowed range")
    return value

class Kernel:
    def __init__(self, database, *, clock=time.time_ns):
        self.database = str(database)
        if self.database == ":memory:":
            raise Invalid("use a persistent database path")
        self.clock = clock
        # Transactions are connection-local; principal binding is not global thread state.
        import threading
        self._transaction_actor = threading.local()
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(Path(__file__).with_name("schema.sql").read_text())
            from .projection import install
            install(db)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.database, isolation_level=None, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
            yield db
        finally:
            db.close()

    @contextmanager
    def transaction(self, *, write=True):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                if write:
                    from .projection import pending_empty, seal
                    pending_empty(db)
                    self._transaction_actor.value = None
                yield db
                if write:
                    seal(self, db, self._transaction_actor.value)
                db.commit()
            except BaseException:
                db.rollback()
                raise
            finally:
                if write:
                    self._transaction_actor.value = None

    def _event(self, db, p, kind, payload):
        previous_actor = getattr(self._transaction_actor, "value", None)
        if previous_actor is not None and previous_actor != p:
            raise IntegrityError("multiple transaction actors")
        self._transaction_actor.value = p
        last = db.execute("SELECT seq,digest FROM events WHERE tenant=? ORDER BY seq DESC LIMIT 1",
                          (p.tenant,)).fetchone()
        event = {"tenant": p.tenant, "seq": last["seq"]+1 if last else 1,
                 "at_ns": self.clock(), "actor": p.subject, "kind": kind,
                 "payload": payload, "prev_hash": last["digest"] if last else ZERO}
        db.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?)",
                   (event["tenant"], event["seq"], event["at_ns"], event["actor"], kind,
                    canonical(payload), event["prev_hash"], digest(event)))
        return event["seq"]

    def _latest(self, db, p, path):
        return db.execute("SELECT * FROM memory WHERE tenant=? AND path=? ORDER BY version DESC LIMIT 1",
                          (p.tenant, path)).fetchone()

    def _insert_memory(self, db, p, path, body, source, state, version, expires_ns, kind):
        record = {"tenant": p.tenant, "path": path, "version": version, "body": body,
                  "source": source, "state": state, "author": p.subject, "expires_ns": expires_ns}
        checksum = digest(record)
        db.execute("INSERT INTO memory VALUES (?,?,?,?,?,?,?,?,?)",
                   (p.tenant, path, version, body, source, state, p.subject, checksum, expires_ns))
        # Audit evidence avoids copying raw memory bodies.
        self._event(db, p, kind, {"path": path, "version": version, "digest": checksum, "state": state})
        return {"path": path, "version": version, "state": state, "digest": checksum}

    def put(self, p, path, body, *, source, expected_version, ttl_seconds=None):
        path = canonical_path(path)
        authorize(p, path, "write")
        body = bounded_text(body)
        source = bounded_text(source, 512)
        expected_version = integer(expected_version, 0, 2**31-1)
        if ttl_seconds is not None:
            integer(ttl_seconds, 1, 31_536_000)
        if path.startswith("/platform/") and ttl_seconds is not None:
            raise Invalid("platform policy may not expire")
        # Imported / agent-generated text is inert & quarantined until separate review.
        state = "trusted" if p.role == "admin" and path.startswith("/platform/") else "quarantined"
        expires = None if ttl_seconds is None else self.clock() + ttl_seconds * 10**9
        with self.transaction() as db:
            from .manifest import scope
            scope(self,db,p,"write",path)
            old = self._latest(db, p, path)
            if (old["version"] if old else 0) != expected_version:
                raise Conflict("version mismatch")
            return self._insert_memory(db, p, path, body, source, state,
                                       expected_version+1, expires, "memory.write")

    @staticmethod
    def _check_record(row):
        record = dict(row)
        checksum = record.pop("digest")
        if not hmac.compare_digest(checksum, digest(record)):
            raise IntegrityError("memory digest mismatch")

    def promote(self, p, path, *, expected_version, reason):
        path = canonical_path(path)
        authorize(p, path, "promote")
        reason = bounded_text(reason, 512)
        integer(expected_version, 1, 2**31-1)
        with self.transaction() as db:
            old = self._latest(db, p, path)
            if not old or old["version"] != expected_version or old["state"] != "quarantined":
                raise Conflict("no matching quarantined version")
            self._check_record(old)
            if old["author"] == p.subject:
                raise Denied("independent approval required")
            if old["expires_ns"] is not None and old["expires_ns"] <= self.clock():
                raise Conflict("expired memory")
            new = self._insert_memory(db, p, path, old["body"], old["source"], "trusted",
                                      expected_version+1, old["expires_ns"], "memory.promote")
            self._event(db, p, "review.record", {"path": path, "version": expected_version,
                                               "reason": reason})
            return new

    def read(self, p, path, *, version=None, review=False):
        path = canonical_path(path)
        authorize(p, path, "read")
        if review:
            require(p, "reviewer", "admin")
        if version is not None:
            integer(version, 1, 2**31-1)
        with self.transaction(write=False) as db:
            from .manifest import scope
            scope(self,db,p,"read",path)
            if version is None:
                row = self._latest(db, p, path)
            else:
                row = db.execute("SELECT * FROM memory WHERE tenant=? AND path=? AND version=?",
                                 (p.tenant, path, version)).fetchone()
            if not row or (row["state"] != "trusted" and not review):
                raise Denied("memory unavailable")
            if row["expires_ns"] is not None and row["expires_ns"] <= self.clock():
                raise Denied("memory unavailable")
            self._check_record(row)
            if row["state"]=="trusted":
                from .freshness import current
                if not current(self,db,p,row):
                    raise Denied("memory evidence no longer current")
            return dict(row)

    def context(self, p, query, *, max_chars=8000, limit=10):
        """Lexical, deterministic retrieval of only authorized, approved, current memory."""
        from .retrieval import compile_context
        return compile_context(self, p, query, max_chars=max_chars, limit=limit)

    def events(self, p, *, after=0, limit=1000):
        require(p, "admin", "reviewer")
        integer(after, 0, 2**63-1)
        integer(limit, 1, 1000)
        with self.transaction(write=False) as db:
            rows = db.execute("SELECT * FROM events WHERE tenant=? AND seq>? ORDER BY seq LIMIT ?",
                              (p.tenant, after, limit))
            return [dict(row) | {"payload": json.loads(row["payload"])} for row in rows]

    def _verify_ledger(self, db, tenant):
        previous = ZERO
        count = 0
        for row in db.execute("SELECT * FROM events WHERE tenant=? ORDER BY seq", (tenant,)):
            event = dict(row)
            checksum = event.pop("digest")
            event["payload"] = json.loads(event["payload"])
            count += 1
            if event["seq"] != count or event["prev_hash"] != previous or digest(event) != checksum:
                raise IntegrityError("event chain mismatch")
            previous = checksum
        return {"tenant": tenant, "seq": count, "digest": previous}

    def verify(self, p, *, checkpoint=None, key=None):
        require(p, "admin", "reviewer")
        with self.transaction(write=False) as db:
            head = self._verify_ledger(db, p.tenant)
            if checkpoint is not None:
                if not isinstance(key, bytes) or len(key) < 32:
                    raise Invalid("external checkpoint key must be at least 32 bytes")
                if not isinstance(checkpoint, dict) or set(checkpoint) != {"tenant", "seq", "digest", "mac"}:
                    raise IntegrityError("invalid checkpoint")
                data = {k: checkpoint[k] for k in ("tenant", "seq", "digest")}
                expected = hmac.new(key, canonical(data).encode(), hashlib.sha256).hexdigest()
                if data["tenant"] != p.tenant or not hmac.compare_digest(expected, checkpoint["mac"]):
                    raise IntegrityError("checkpoint authentication failed")
                seq = integer(data["seq"], 0, 2**63-1)
                row = db.execute("SELECT digest FROM events WHERE tenant=? AND seq=?", (p.tenant, seq)).fetchone()
                actual = ZERO if seq == 0 else row["digest"] if row else None
                if actual != data["digest"] or seq > head["seq"]:
                    raise IntegrityError("checkpoint history missing or changed")
            # Compare all memory rows with their corresponding immutable evidence.
            evidence = {}
            for row in db.execute("SELECT payload FROM events WHERE tenant=? AND kind IN ('memory.write','memory.promote')", (p.tenant,)):
                e = json.loads(row["payload"])
                evidence[(e["path"], e["version"])] = e["digest"]
            for row in db.execute("SELECT * FROM memory WHERE tenant=?", (p.tenant,)):
                self._check_record(row)
                if evidence.pop((row["path"], row["version"]), None) != row["digest"]:
                    raise IntegrityError("memory evidence mismatch")
            if evidence:
                raise IntegrityError("memory history missing")
            from .projection import verify
            verify(db,p.tenant)
            return head

    def checkpoint(self, p, key):
        require(p, "admin", "reviewer")
        if not isinstance(key, bytes) or len(key) < 32:
            raise Invalid("external checkpoint key must be at least 32 bytes")
        head = self.verify(p)
        return head | {"mac": hmac.new(key, canonical(head).encode(), hashlib.sha256).hexdigest()}

    def assess(self, p, subject, metrics, *, critical=False):
        require(p, "reviewer", "admin")
        identifier(subject)
        if subject == p.subject:
            raise Denied("independent assessment required")
        if type(critical) is not bool:
            raise Invalid("critical must be boolean")
        score, level = trust_score(metrics, critical)
        with self.transaction() as db:
            if db.execute("SELECT 1 FROM tenant_enforcement WHERE tenant=?",(p.tenant,)).fetchone():
                raise Denied("strict tenants require evidence-derived performance refresh")
            db.execute("INSERT INTO trust VALUES (?,?,?,?,?) ON CONFLICT(tenant,subject) DO UPDATE SET score=excluded.score,level=excluded.level,updated_ns=excluded.updated_ns",
                       (p.tenant, subject, score, level, self.clock()))
            self._event(db, p, "trust.assess", {"subject": subject, "metrics": metrics,
                                              "critical": critical, "score": score, "level": level})
        return {"score": score, "level": level}

    def trust(self, p, subject=None):
        subject = identifier(subject or p.subject)
        if subject != p.subject:
            require(p, "admin", "reviewer", "orchestrator")
        with self.transaction(write=False) as db:
            row = db.execute("SELECT score,level,updated_ns FROM trust WHERE tenant=? AND subject=?",
                             (p.tenant, subject)).fetchone()
            return dict(row) if row else {"score": 0, "level": 1, "updated_ns": None}

    def set_budget(self, p, subject, units):
        require(p, "admin")
        identifier(subject)
        integer(units, 0, 10**12)
        with self.transaction() as db:
            db.execute("INSERT INTO budgets VALUES (?,?,?) ON CONFLICT(tenant,subject) DO UPDATE SET remaining=excluded.remaining",
                       (p.tenant, subject, units))
            self._event(db, p, "budget.set", {"subject": subject, "remaining": units})

    def submit(self, p, task_id, crew, payload, dependencies=()):
        from .workflow import submit
        return submit(self, p, task_id, crew, payload, dependencies)

    def claim(self, p, *, lease_seconds=30):
        from .workflow import claim
        return claim(self, p, lease_seconds)

    def complete(self, p, task_id, fence, result, *, failed=False):
        from .workflow import complete
        return complete(self, p, task_id, fence, result, failed=failed)

    def resolve_fact(self, p, subject, predicate, *, valid_at_ns=None, known_at_ns=None):
        from .knowledge import resolve
        return resolve(self, p, subject, predicate, valid_at_ns=valid_at_ns, known_at_ns=known_at_ns)

    def task_status(self, p, task_id):
        identifier(task_id)
        with self.transaction(write=False) as db:
            row = db.execute("SELECT * FROM tasks WHERE tenant=? AND task_id=?", (p.tenant, task_id)).fetchone()
            if not row:
                raise Denied("task inaccessible")
            if p.role not in {"admin", "reviewer", "orchestrator"} and (p.role != "agent" or row["owner"] != p.subject):
                raise Denied("task inaccessible")
            if p.role=="agent":
                from .manifest import scope
                scope(self,db,p,"task")
                if row["result"] is not None and row["state"]=="complete":
                    from .workflow import validate_task_evidence
                    validate_task_evidence(self,db,p,row)
            return {"task_id": task_id, "crew": row["crew"], "state": row["state"],
                    "attempts": row["attempts"], "fence": row["fence"],
                    "result": json.loads(row["result"]) if row["result"] else None}

    def snapshot(self, p, through=None):
        from .projection import snapshot
        return snapshot(self,p,through)

    def request_approval(self,p,approval_id,service,payload,*,ttl_seconds=300):
        from .approvals import request
        return request(self,p,approval_id,service,payload,ttl_seconds)

    def decide_approval(self,p,approval_id,*,approve,reviewed_payload=None):
        from .approvals import decide
        return decide(self,p,approval_id,approve,reviewed_payload)

    def explore_graph(self,p,subject,*,max_depth=2,max_edges=50):
        from .graph import explore
        return explore(self,p,subject,max_depth=max_depth,max_edges=max_edges)

    def hybrid_context(self,p,query,*,max_chars=8000,limit=10):
        from .hybrid import retrieve
        return retrieve(self,p,query,max_chars=max_chars,limit=limit)

    def renew(self,p,task_id,fence,*,lease_seconds=30):
        from .workflow import renew
        return renew(self,p,task_id,fence,lease_seconds)

    def cancel(self,p,task_id,*,reason):
        from .workflow import cancel
        return cancel(self,p,task_id,reason)

    def operations(self,p):
        from .ops import summary
        return summary(self,p)
