"""Single-use independent action approvals bound to exact canonical request."""
from .policy import require, identifier, Denied, Conflict, Invalid
from .kernel import bounded_text, canonical, digest, integer

def request(kernel,p,approval_id,service,payload,ttl_seconds):
    require(p,"agent")
    identifier(approval_id)
    identifier(service)
    integer(ttl_seconds,1,3600)
    bounded_text(canonical(payload),32_000)
    request_hash = digest(payload)
    with kernel.transaction() as db:
        from .manifest import scope
        scope(kernel,db,p,"service",service)
        if db.execute("SELECT 1 FROM approvals WHERE tenant=? AND approval_id=?",(p.tenant,approval_id)).fetchone():
            raise Conflict("approval id already used")
        expires_ns = kernel.clock()+ttl_seconds*10**9
        db.execute("INSERT INTO approvals VALUES(?,?,?,?,?,?,?,NULL,'pending')",
                   (p.tenant,approval_id,p.subject,service,request_hash,expires_ns,p.subject))
        kernel._event(db,p,"approval.request",{"approval_id":approval_id,"service":service,
                                               "request_hash":request_hash,"expires_ns":expires_ns})
    return {"approval_id":approval_id,"state":"pending","expires_ns":expires_ns}

def decide(kernel,p,approval_id,approve,reviewed_payload=None):
    require(p,"admin","reviewer")
    identifier(approval_id)
    if type(approve) is not bool:
        raise Invalid("approval decision must be boolean")
    with kernel.transaction() as db:
        row=db.execute("SELECT * FROM approvals WHERE tenant=? AND approval_id=?",(p.tenant,approval_id)).fetchone()
        if not row or row["state"]!="pending" or row["expires_ns"]<=kernel.clock():
            raise Conflict("approval unavailable")
        if row["requested_by"]==p.subject:
            raise Denied("independent action approval required")
        if approve and digest(reviewed_payload)!=row["request_hash"]:
            raise Denied("reviewed content does not match request")
        state="approved" if approve else "rejected"
        db.execute("UPDATE approvals SET state=?,approved_by=? WHERE tenant=? AND approval_id=?",
                   (state,p.subject,p.tenant,approval_id))
        kernel._event(db,p,"approval.decide",{"approval_id":approval_id,"state":state})
    return {"approval_id":approval_id,"state":state}

def consume(kernel,db,p,approval_id,service,request_hash):
    if approval_id is None:
        raise Denied("independent action approval required")
    identifier(approval_id)
    row=db.execute("SELECT * FROM approvals WHERE tenant=? AND approval_id=?",(p.tenant,approval_id)).fetchone()
    if (not row or row["state"]!="approved" or row["expires_ns"]<=kernel.clock()
        or row["subject"]!=p.subject or row["service"]!=service or row["request_hash"]!=request_hash):
        raise Denied("approval not valid for request")
    db.execute("UPDATE approvals SET state='consumed' WHERE tenant=? AND approval_id=?",(p.tenant,approval_id))
    kernel._event(db,p,"approval.consume",{"approval_id":approval_id,"service":service,"request_hash":request_hash})
