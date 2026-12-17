"""Governed service dispatch. No network adapters enabled in the reference build."""
from dataclasses import dataclass
import json
from typing import Callable
from .policy import require, identifier, Denied, Invalid, Conflict
from .kernel import canonical, digest, bounded_text, integer

@dataclass(frozen=True)
class Service:
    name: str
    crews: frozenset[str]
    units: int
    minimum_level: int
    handler: Callable
    approval_required: bool = False
    task_required: bool = False
    ticket_required: bool = False

    def __post_init__(self):
        identifier(self.name)
        integer(self.units, 1, 10**9)
        integer(self.minimum_level, 1, 5)
        if not self.crews or not callable(self.handler) or type(self.approval_required) is not bool or type(self.task_required) is not bool or type(self.ticket_required) is not bool:
            raise Invalid("invalid service")

class Gateway:
    """Trusted registry + atomic reservation + dispatch outside the transaction.

    A crash after dispatch can leave an indeterminate reservation. It is never
    automatically dispatched twice. Operators reconcile with external evidence.
    """
    def __init__(self, kernel, services, *, capabilities=None):
        self.kernel = kernel
        self.services = {}
        self.capabilities=capabilities
        for entry in services:
            if entry.name in self.services:
                raise Invalid("duplicate service")
            self.services[entry.name] = entry

    def invoke(self, p, call_id, service, payload, *, approval_id=None, task_id=None, fence=None, capability=None):
        require(p, "agent")
        identifier(call_id)
        identifier(service)
        request_hash = digest(payload)
        bounded_text(canonical(payload), 32_000)
        spec = self.services.get(service)
        if not spec or p.crew not in spec.crews:
            raise Denied("service not authorized")
        with self.kernel.transaction() as db:
            from .manifest import scope
            scope(self.kernel,db,p,"service",service)
            existing = db.execute("SELECT * FROM calls WHERE tenant=? AND call_id=?",
                                  (p.tenant, call_id)).fetchone()
            if existing:
                if (existing["subject"], existing["service"], existing["request_hash"]) != (p.subject, service, request_hash):
                    raise Conflict("idempotency key bound to a different request")
                if existing["state"] == "complete":
                    return {"state": "complete", "result": json.loads(existing["result"]), "replayed": True}
                raise Conflict("call already reserved or indeterminate; reconcile before new request")
            score = db.execute("SELECT level,score,updated_ns FROM trust WHERE tenant=? AND subject=?",
                               (p.tenant, p.subject)).fetchone()
            # A positive trust score must be current and cannot outweigh allowlists.
            if not score or score["score"] < 60 or score["level"] < spec.minimum_level:
                raise Denied("insufficient evaluated trust")
            age = self.kernel.clock() - score["updated_ns"]
            if not 0 <= age <= 24*3600*10**9:
                raise Denied("trust evaluation expired")
            from .vibe import require_current_evidence
            require_current_evidence(self.kernel,db,p,spec.minimum_level)
            from .circuit import admit
            admit(self.kernel,db,p,"service",service,call_id)
            if spec.approval_required:
                from .approvals import consume
                consume(self.kernel,db,p,approval_id,service,request_hash)
            if spec.task_required or task_id is not None or fence is not None:
                from .workflow import active_lease
                active_lease(self.kernel,db,p,task_id,fence)
            if spec.ticket_required:
                if self.capabilities is None:
                    raise Denied("capability broker not configured")
                self.capabilities.consume(db,p,capability,service=service,call_id=call_id,task_id=task_id,
                                          fence=fence,request_hash=request_hash)
            elif capability is not None:
                raise Denied("unexpected capability")
            debit = db.execute("UPDATE budgets SET remaining=remaining-? WHERE tenant=? AND subject=? AND remaining>=?",
                               (spec.units, p.tenant, p.subject, spec.units))
            if debit.rowcount != 1:
                raise Denied("insufficient budget")
            db.execute("INSERT INTO calls VALUES (?,?,?,?,?,?,?,NULL)",
                       (p.tenant, call_id, p.subject, service, request_hash, spec.units, "reserved"))
            self.kernel._event(db, p, "service.reserve", {"call_id": call_id, "service": service,
                                                        "units": spec.units, "request_hash": request_hash,
                                                        "task_id": task_id,"fence": fence,"approval_id":approval_id})
        try:
            result = spec.handler(payload)
            encoded = bounded_text(canonical(result), 32_000)
        except Exception:
            with self.kernel.transaction() as db:
                changed=db.execute("UPDATE calls SET state='indeterminate' WHERE tenant=? AND call_id=? AND state='reserved'",
                           (p.tenant, call_id))
                if changed.rowcount:
                    from .circuit import failure
                    failure(self.kernel,db,p,"service",service,call_id)
                self.kernel._event(db, p, "service.indeterminate", {"call_id": call_id})
            raise Conflict("dispatch outcome uncertain; reservation retained") from None
        try:
            with self.kernel.transaction() as db:
                scope(self.kernel,db,p,"service",service)
                if spec.task_required or task_id is not None or fence is not None:
                    from .workflow import active_lease
                    active_lease(self.kernel,db,p,task_id,fence)
                updated = db.execute("UPDATE calls SET state='complete', result=? WHERE tenant=? AND call_id=? AND state='reserved'",
                                     (encoded, p.tenant, call_id))
                if updated.rowcount != 1:
                    raise Conflict("reservation changed")
                from .circuit import success
                success(self.kernel,db,p,"service",service,call_id)
                self.kernel._event(db, p, "service.complete", {"call_id": call_id, "result_digest": digest(result)})
        except (Denied,Conflict):
            with self.kernel.transaction() as db:
                changed=db.execute("UPDATE calls SET state='indeterminate' WHERE tenant=? AND call_id=? AND state='reserved'",
                           (p.tenant,call_id))
                if changed.rowcount:
                    from .circuit import failure
                    failure(self.kernel,db,p,"service",service,call_id)
                self.kernel._event(db,p,"service.indeterminate",{"call_id":call_id,"reason":"post_dispatch_authorization_changed"})
            raise Conflict("dispatch authorization changed; reservation retained") from None
        return {"state": "complete", "result": result, "replayed": False}

    def reconcile(self, p, call_id, *, evidence, outcome):
        """Terminal operator disposition. Never dispatches or refunds a request."""
        require(p, "reviewer", "admin")
        identifier(call_id)
        evidence = bounded_text(evidence, 2048)
        if outcome not in {"confirmed_effect", "confirmed_no_effect", "abandoned"}:
            raise Invalid("invalid reconciliation outcome")
        with self.kernel.transaction() as db:
            row = db.execute("SELECT state,subject FROM calls WHERE tenant=? AND call_id=?", (p.tenant, call_id)).fetchone()
            if not row or row["state"] not in {"reserved", "indeterminate"}:
                raise Conflict("no unresolved reservation")
            # Active reserved dispatch may still be running. Never settle it here.
            if row["state"] == "reserved":
                raise Conflict("reserved call needs out-of-band worker shutdown and recovery")
            if row["subject"] == p.subject:
                raise Denied("independent reconciliation required")
            db.execute("UPDATE calls SET state=? WHERE tenant=? AND call_id=?",
                       ("reconciled_"+outcome, p.tenant, call_id))
            self.kernel._event(db, p, "service.reconcile", {"call_id": call_id, "evidence": evidence, "outcome": outcome})
        return {"call_id": call_id, "state": "reconciled_"+outcome}

def local_services():
    from .worker_exec import execute
    return [
        Service("checksum", frozenset({"operate", "analyze", "oversight"}), 1, 2,
                lambda payload: execute("checksum",payload)),
        Service("word-count", frozenset({"communicate", "analyze"}), 1, 2,
                lambda payload: execute("word-count",payload)),
        Service("checksum-governed",frozenset({"analyze","operate","oversight"}),1,2,
                lambda payload: execute("checksum",payload),approval_required=True,task_required=True,ticket_required=True),
        Service("extract-terms",frozenset({"analyze","oversight"}),2,2,
                lambda payload: execute("extract-terms",payload),approval_required=True,task_required=True),
    ]
